from dataclasses import dataclass, field
from datetime import timedelta
from typing import Awaitable, Optional
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_mock
from pydantic import ValidationError
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.agent.agent_director.abstract_agent_director import ConversationPhase
from app.agent.experience import ExperienceEntity
from app.agent.experience.upgrade_experience import get_editable_experience
from app.application_state import ApplicationStateManager
from app.metrics.services.service import IMetricsService
from app.store.database_application_state_store import DatabaseApplicationStateStore
from app.vector_search.esco_entities import SkillEntity
from app.metrics.types import UserAccountCreatedEvent
from app.integration.repository import ExternalUserRepository
from app.integration.return_url_validation import InvalidReturnUrlError
from app.integration.service import IntegrationService, ExternalUserConflictError, InvalidHandoffLinkError, \
    ExternalUserNotFoundError, InvalidWebhookError, hash_link_token
from app.integration.types import CreateExternalUserRequest, HandoffAction, ExternalUserConflict, HandoffLink, \
    ExternalUser
from app.integration.webhooks.events import ConversationCompleted
from app.integration.webhooks.notifier import WebhookNotifier
from app.integration.webhooks.repository import WebhookDeliveryRepository
from app.integration.webhooks.testing import decrypt
from app.integration.webhooks.types import WebhookEvent, WebhookNotification, DeliveryStatus
from app.users.repositories import UserPreferenceRepository
from app.users.preferences_service import UserPreferencesService
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from app.users.types import UserPreferencesRepositoryUpdateRequest, UserPreferencesUpdateRequest
from common_libs.time_utilities import get_now

_FRONTEND_URL = "https://compass.example.org"
_TTL_MINUTES = 60
_PARTNER_ORIGIN = "https://partner.example.org"
_PARTNER_API_ORIGIN = "https://api.partner.example.org"
_WEBHOOK_SECRET = "s" * 43  # nosec B105 # test fixture, not a credential


@dataclass
class _FakeUser:
    uid: str
    email: str
    custom_claims: Optional[dict] = None
    disabled: bool = False


@dataclass
class _FakeFirebase:
    """ The Firebase calls of IntegrationFirebase, on an in-memory user pool. """
    users: dict[str, _FakeUser] = field(default_factory=dict)
    created_emails: list[str] = field(default_factory=list)

    def add_user(self, email: str, **kwargs) -> _FakeUser:
        user = _FakeUser(uid=f"uid-{len(self.users) + 1}", email=email, **kwargs)
        self.users[user.uid] = user
        return user

    def get_user_by_email(self, email: str) -> Optional[_FakeUser]:
        return next((u for u in self.users.values() if u.email == email), None)

    def get_user(self, user_id: str) -> Optional[_FakeUser]:
        return self.users.get(user_id)

    def create_user(self, email: str) -> _FakeUser:
        self.created_emails.append(email)
        return self.add_user(email)

    def create_custom_token(self, user_id: str) -> str:
        return f"custom-token-for-{user_id}"


@dataclass
class _Setup:
    service: IntegrationService
    firebase: _FakeFirebase
    users: ExternalUserRepository
    user_preferences: UserPreferenceRepository
    metrics_service: AsyncMock
    state_manager: ApplicationStateManager
    state_store: DatabaseApplicationStateStore
    db: AsyncIOMotorDatabase


@pytest.fixture(scope="function")
async def setup(in_memory_application_database: Awaitable[AsyncIOMotorDatabase],
                setup_application_config) -> _Setup:
    # the metric events read the application config
    db = await in_memory_application_database
    firebase = _FakeFirebase()
    users = ExternalUserRepository(db)
    user_preferences = UserPreferenceRepository(db)
    metrics_service = AsyncMock(spec=IMetricsService)
    state_store = DatabaseApplicationStateStore(db)
    state_manager = ApplicationStateManager(store=state_store)
    service = _service(users, user_preferences, UserPreferencesService(user_preferences, metrics_service),
                       state_store, firebase, webhooks_enabled=True)
    return _Setup(service, firebase, users, user_preferences, metrics_service, state_manager, state_store, db)


def _service(users, user_preferences, user_preferences_service, state_store, firebase, *,
             webhooks_enabled: bool) -> IntegrationService:
    return IntegrationService(
        user_repository=users,
        user_preferences_repository=user_preferences,
        user_preferences_service=user_preferences_service,
        application_state_store=state_store,
        firebase=firebase,  # type: ignore[arg-type]
        link_ttl_minutes=_TTL_MINUTES,
        frontend_url=_FRONTEND_URL,
        default_language="es-ES",
        return_url_origins=[_PARTNER_ORIGIN],
        webhooks_enabled=webhooks_enabled,
        webhook_url_origins=[_PARTNER_API_ORIGIN],
    )


def _request(external_id: str = "ext-1", email: str = "person@example.com",
             action: HandoffAction = HandoffAction.BUILD_PROFILE) -> CreateExternalUserRequest:
    return CreateExternalUserRequest(external_id=external_id, email=email, action=action)


def _token_of(url: str) -> str:
    return url.split("token=", 1)[1]


async def _assert_conflict(s: _Setup, request: CreateExternalUserRequest, expected: ExternalUserConflict):
    with pytest.raises(ExternalUserConflictError) as e:
        await s.service.create_user(request)
    assert e.value.conflict == expected


class TestCreateUser:
    @pytest.mark.asyncio
    async def test_new_user(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user the instance does not know
        given_request = _request()

        # WHEN the platform creates it
        actual_created, actual = await s.service.create_user(given_request)

        # THEN it is reported as created
        assert actual_created is True
        assert actual.user.external_id == "ext-1"
        assert actual.user.email == "person@example.com"
        # AND a Firebase account was created for its email, and recorded on the user
        assert s.firebase.created_emails == ["person@example.com"]
        actual_user = s.firebase.get_user_by_email("person@example.com")
        assert (await s.users.find_by_external_id("ext-1")).user_id == actual_user.uid
        # AND the preferences were created like a registration: default language, one session, consent not given
        actual_preferences = await s.user_preferences.get_user_preference_by_user_id(actual_user.uid)
        assert actual_preferences.language == "es-ES"
        assert len(actual_preferences.sessions) == 1
        assert actual_preferences.accepted_tc is None
        assert actual_preferences.invitation_code is None
        assert actual_preferences.sensitive_personal_data_requirement == \
            SensitivePersonalDataRequirement.NOT_AVAILABLE.value
        # AND the account creation was recorded
        s.metrics_service.record_event.assert_awaited_once()
        actual_event = s.metrics_service.record_event.await_args.args[0]
        assert isinstance(actual_event, UserAccountCreatedEvent)
        # AND an hand-off link to the frontend was issued, valid for the configured time
        assert actual.link.url.startswith(f"{_FRONTEND_URL}/#/handoff?token=")
        assert len(_token_of(actual.link.url)) >= 40
        assert abs(actual.link.expires_at - (get_now() + timedelta(minutes=_TTL_MINUTES))) < timedelta(seconds=30)

    @pytest.mark.asyncio
    async def test_resubmit_is_idempotent_and_replaces_the_link(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user created with a link
        _, given_first = await s.service.create_user(_request())

        # WHEN the platform sends the same user again
        actual_created, actual = await s.service.create_user(_request())

        # THEN it is reported as existing, with the original creation time
        assert actual_created is False
        assert actual.user.created_at == given_first.user.created_at
        # AND no second account or preferences were created
        assert s.firebase.created_emails == ["person@example.com"]
        s.metrics_service.record_event.assert_awaited_once()
        # AND the new link works and the old one no longer does
        assert actual.link.url != given_first.link.url
        await s.service.exchange_link(_token_of(actual.link.url))
        with pytest.raises(InvalidHandoffLinkError):
            await s.service.exchange_link(_token_of(given_first.link.url))

    @pytest.mark.asyncio
    async def test_email_is_matched_case_insensitively(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user created with a lowercase email
        await s.service.create_user(_request(email="person@example.com"))

        # WHEN it is sent again with different case and spaces
        actual_created, _ = await s.service.create_user(_request(email="  Person@Example.COM "))

        # THEN it is the same user
        assert actual_created is False

    @pytest.mark.asyncio
    async def test_external_id_with_other_email_is_a_conflict(self, setup: Awaitable[_Setup]):
        s = await setup
        await s.service.create_user(_request(external_id="ext-1", email="person@example.com"))
        await _assert_conflict(s, _request(external_id="ext-1", email="other@example.com"),
                               ExternalUserConflict.EXTERNAL_ID_BOUND_TO_OTHER_EMAIL)

    @pytest.mark.asyncio
    async def test_email_with_other_external_id_is_a_conflict(self, setup: Awaitable[_Setup]):
        s = await setup
        await s.service.create_user(_request(external_id="ext-1", email="person@example.com"))
        await _assert_conflict(s, _request(external_id="ext-2", email="person@example.com"),
                               ExternalUserConflict.EMAIL_BOUND_TO_OTHER_EXTERNAL_ID)

    @pytest.mark.asyncio
    async def test_existing_account_not_created_by_the_api_is_refused(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN an account that signed up by itself
        s.firebase.add_user("person@example.com")

        # WHEN the platform creates a user with that email
        # THEN it is refused
        await _assert_conflict(s, _request(), ExternalUserConflict.ACCOUNT_ALREADY_EXISTS)
        # AND nothing was recorded, so a later request is refused too
        assert await s.users.find_by_external_id("ext-1") is None

    @pytest.mark.asyncio
    async def test_existing_admin_account_is_refused(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN an admin account with the email
        s.firebase.add_user("person@example.com", custom_claims={"role": "admin"})

        # WHEN the platform creates a user with that email
        # THEN it is refused
        await _assert_conflict(s, _request(), ExternalUserConflict.ACCOUNT_ALREADY_EXISTS)

    @pytest.mark.asyncio
    async def test_retry_after_a_half_finished_request_completes_it(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN an earlier request that recorded the user and created its account, then failed
        now = get_now()
        await s.users.insert(ExternalUser(external_id="ext-1", email="person@example.com",
                                          created_at=now, updated_at=now))
        given_user = s.firebase.add_user("person@example.com")

        # WHEN the platform retries
        actual_created, actual = await s.service.create_user(_request())

        # THEN the user is completed with that account, without creating another one
        assert actual_created is False
        assert (await s.users.find_by_external_id("ext-1")).user_id == given_user.uid
        assert s.firebase.created_emails == []
        assert await s.user_preferences.get_user_preference_by_user_id(given_user.uid) is not None
        assert actual.link is not None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_change", [
        pytest.param({"custom_claims": {"role": "admin"}}, id="given custom claims"),
        pytest.param({"disabled": True}, id="disabled"),
    ])
    async def test_account_changed_after_creation_is_not_eligible(self, setup: Awaitable[_Setup],
                                                                  given_change: dict):
        s = await setup
        # GIVEN a user whose account was later given custom claims, or disabled
        await s.service.create_user(_request())
        given_user = s.firebase.get_user_by_email("person@example.com")
        for key, value in given_change.items():
            setattr(given_user, key, value)

        # WHEN the platform sends it again
        # THEN it is refused
        await _assert_conflict(s, _request(), ExternalUserConflict.ACCOUNT_NOT_ELIGIBLE)

    @pytest.mark.asyncio
    async def test_account_deleted_after_creation_is_not_eligible(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user whose account was deleted in Firebase
        await s.service.create_user(_request())
        s.firebase.users.clear()

        # WHEN the platform sends it again
        # THEN it is refused
        await _assert_conflict(s, _request(), ExternalUserConflict.ACCOUNT_NOT_ELIGIBLE)

    @pytest.mark.asyncio
    async def test_concurrent_request_for_the_same_user(self, setup: Awaitable[_Setup],
                                                        mocker: pytest_mock.MockerFixture):
        s = await setup
        # GIVEN a concurrent request recorded the same user between our lookup and our insert
        now = get_now()
        await s.users.insert(ExternalUser(external_id="ext-1", email="person@example.com",
                                          created_at=now, updated_at=now))
        original_find = s.users.find_by_external_id
        mocker.patch.object(s.users, "find_by_external_id",
                            side_effect=[None, await original_find("ext-1")])
        mocker.patch.object(s.users, "find_by_email", return_value=None)

        # WHEN this request goes on
        actual_created, actual = await s.service.create_user(_request())

        # THEN it uses that user
        assert actual_created is False
        assert actual.user.created_at == (await original_find("ext-1")).created_at


class TestExchangeLink:
    @pytest.mark.asyncio
    async def test_link_is_reusable_until_it_expires(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user with a link to the conversation
        _, given = await s.service.create_user(_request())
        given_token = _token_of(given.link.url)
        given_user = s.firebase.get_user_by_email("person@example.com")

        # WHEN the link is opened twice
        actual_first = await s.service.exchange_link(given_token)
        actual_second = await s.service.exchange_link(given_token)

        # THEN both give a custom token for the user and the landing action
        for actual in (actual_first, actual_second):
            assert actual.custom_token == f"custom-token-for-{given_user.uid}"
            assert actual.action == HandoffAction.BUILD_PROFILE

    @pytest.mark.asyncio
    async def test_create_action_is_returned(self, setup: Awaitable[_Setup]):
        s = await setup
        _, given = await s.service.create_user(_request(action=HandoffAction.CREATE))
        assert (await s.service.exchange_link(_token_of(given.link.url))).action == HandoffAction.CREATE

    @pytest.mark.asyncio
    async def test_unknown_token_is_invalid(self, setup: Awaitable[_Setup]):
        s = await setup
        with pytest.raises(InvalidHandoffLinkError):
            await s.service.exchange_link("not-a-real-token")

    @pytest.mark.asyncio
    async def test_expired_link_is_invalid(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN an existing user whose link has expired
        await s.service.create_user(_request())
        await s.users.set_link("ext-1", HandoffLink(token_hash=hash_link_token("expired-token"),
                                                    action=HandoffAction.BUILD_PROFILE,
                                                    expires_at=get_now() - timedelta(days=1)), get_now())

        # WHEN it is opened
        # THEN it is invalid
        with pytest.raises(InvalidHandoffLinkError):
            await s.service.exchange_link("expired-token")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_change", [
        pytest.param({"custom_claims": {"role": "admin"}}, id="given custom claims"),
        pytest.param({"disabled": True}, id="disabled"),
    ])
    async def test_account_changed_after_the_link_was_issued(self, setup: Awaitable[_Setup], given_change: dict):
        s = await setup
        # GIVEN a link, then the account is given custom claims or disabled
        _, given = await s.service.create_user(_request())
        given_user = s.firebase.get_user_by_email("person@example.com")
        for key, value in given_change.items():
            setattr(given_user, key, value)

        # WHEN the link is opened
        # THEN it is invalid
        with pytest.raises(InvalidHandoffLinkError):
            await s.service.exchange_link(_token_of(given.link.url))

    @pytest.mark.asyncio
    async def test_account_deleted_after_the_link_was_issued(self, setup: Awaitable[_Setup]):
        s = await setup
        _, given = await s.service.create_user(_request())
        s.firebase.users.clear()
        with pytest.raises(InvalidHandoffLinkError):
            await s.service.exchange_link(_token_of(given.link.url))


class TestReturnUrl:
    @pytest.mark.asyncio
    async def test_is_stored_echoed_and_replaced_by_the_latest_call(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user created with a return URL
        given_url = f"{_PARTNER_ORIGIN}/perfil?vuelta=1"
        _, actual_first = await s.service.create_user(
            CreateExternalUserRequest(external_id="ext-1", email="person@example.com", return_url=given_url))

        # THEN the response echoes it and it is in the user's preferences, which the frontend loads
        assert actual_first.user.return_url == given_url
        user_id = (await s.users.find_by_external_id("ext-1")).user_id
        assert (await s.user_preferences.get_user_preference_by_user_id(user_id)).return_url == given_url

        # WHEN the platform calls again without a return URL
        _, actual_second = await s.service.create_user(_request())

        # THEN it is removed: the record follows the latest call
        assert actual_second.user.return_url is None
        assert (await s.user_preferences.get_user_preference_by_user_id(user_id)).return_url is None

    def test_users_cannot_set_it_themselves(self):
        # the request of the user-facing preferences update does not accept it (else a user could send themselves
        # anywhere from Compass)
        with pytest.raises(ValidationError):
            UserPreferencesUpdateRequest(user_id="uid-1", return_url="https://other.example.org/")

    @pytest.mark.asyncio
    async def test_not_allowed_is_refused_before_anything_is_created(self, setup: Awaitable[_Setup]):
        s = await setup
        # WHEN a platform creates a user with a return URL on another site
        with pytest.raises(InvalidReturnUrlError):
            await s.service.create_user(CreateExternalUserRequest(
                external_id="ext-1", email="person@example.com", return_url="https://other.example.org/"))

        # THEN no user and no account are created
        assert await s.users.find_by_external_id("ext-1") is None
        assert s.firebase.created_emails == []


def _webhook_request(webhook_url: Optional[str] = f"{_PARTNER_API_ORIGIN}/hook",
                     webhook_secret: Optional[str] = _WEBHOOK_SECRET) -> CreateExternalUserRequest:
    return CreateExternalUserRequest(external_id="ext-1", email="person@example.com",
                                     webhook_url=webhook_url, webhook_secret=webhook_secret)


class TestWebhook:
    @pytest.mark.asyncio
    async def test_is_stored_echoed_and_replaced_by_the_latest_call(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user created with a webhook
        given_url = f"{_PARTNER_API_ORIGIN}/hook"
        _, actual_first = await s.service.create_user(_webhook_request(given_url))

        # THEN the URL and secret are stored, and the response echoes the URL but not the secret
        actual_webhook = (await s.users.find_by_external_id("ext-1")).webhook
        assert actual_webhook.url == given_url
        assert actual_webhook.secret.get_secret_value() == _WEBHOOK_SECRET
        assert actual_first.user.webhook_url == given_url
        assert _WEBHOOK_SECRET not in actual_first.model_dump_json()

        # WHEN the platform calls again with another URL and secret
        given_other_secret = "t" * 43  # nosec B105 # test fixture, not a credential
        await s.service.create_user(_webhook_request(f"{_PARTNER_API_ORIGIN}/other", given_other_secret))

        # THEN both are replaced
        actual_webhook = (await s.users.find_by_external_id("ext-1")).webhook
        assert actual_webhook.url == f"{_PARTNER_API_ORIGIN}/other"
        assert actual_webhook.secret.get_secret_value() == given_other_secret

        # WHEN the platform calls again without a webhook
        _, actual_last = await s.service.create_user(_request())

        # THEN it is removed
        assert (await s.users.find_by_external_id("ext-1")).webhook is None
        assert actual_last.user.webhook_url is None

    @pytest.mark.asyncio
    async def test_not_allowed_is_refused_before_anything_is_created(self, setup: Awaitable[_Setup]):
        s = await setup
        # WHEN a platform creates a user with a webhook on a server that is not allowed (the return URL origin
        # is not enough: webhooks have their own allow-list)
        with pytest.raises(InvalidWebhookError) as e:
            await s.service.create_user(_webhook_request(f"{_PARTNER_ORIGIN}/hook"))

        # THEN no user and no account are created
        assert str(e.value) == "webhook_url is not allowed on this instance."
        assert await s.users.find_by_external_id("ext-1") is None
        assert s.firebase.created_emails == []

    @pytest.mark.asyncio
    async def test_refused_while_webhooks_are_not_enabled(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN an instance where webhooks are not enabled
        service = _service(s.users, s.user_preferences, UserPreferencesService(s.user_preferences, s.metrics_service),
                           s.state_store, s.firebase, webhooks_enabled=False)

        # WHEN a platform creates a user with an allowed webhook
        with pytest.raises(InvalidWebhookError) as e:
            await service.create_user(_webhook_request())

        # THEN it is refused before anything is created: the platform must know nothing will be sent
        assert str(e.value) == "webhooks are not enabled on this instance."
        assert await s.users.find_by_external_id("ext-1") is None

        # AND users without a webhook are still created
        actual_created, _ = await service.create_user(_request())
        assert actual_created is True


def _experience(title: str) -> ExperienceEntity:
    return ExperienceEntity(uuid=f"uuid-{title}", experience_title=title, top_skills=[
        SkillEntity(id="1", UUID="skill-1", preferredLabel="atender a los clientes", altLabels=[],
                    description="...", score=0.5, skillType="skill/competence")])


async def _sessions_of(s: _Setup, external_id: str = "ext-1") -> list[int]:
    user_id = (await s.users.find_by_external_id(external_id)).user_id
    return (await s.user_preferences.get_user_preference_by_user_id(user_id)).sessions


async def _save_conversation(s: _Setup, session_id: int, phase: ConversationPhase, explored: list[ExperienceEntity],
                             deleted: list[ExperienceEntity] = ()) -> None:
    state = await s.state_manager.get_state(session_id)
    state.agent_director_state.current_phase = phase
    state.agent_director_state.conversation_conducted_at = get_now()
    state.explore_experiences_director_state.explored_experiences = [get_editable_experience(e) for e in explored]
    state.explore_experiences_director_state.deleted_experiences = [get_editable_experience(e) for e in deleted]
    await s.state_manager.save_state(state)


class TestGetResults:
    @pytest.mark.asyncio
    async def test_new_user_has_one_conversation_not_completed(self, setup: Awaitable[_Setup]):
        s = await setup
        await s.service.create_user(_request())

        actual = await s.service.get_results("ext-1")

        assert actual.external_id == "ext-1"
        assert actual.email == "person@example.com"
        assert len(actual.conversations) == 1
        assert actual.conversations[0].conversation_completed is False
        assert actual.conversations[0].conversation_conducted_at is None
        assert actual.conversations[0].experiences == []

    @pytest.mark.asyncio
    async def test_completed_conversation_has_the_explored_experiences_only(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user who finished their conversation with one experience and deleted another one
        await s.service.create_user(_request())
        session_id = (await _sessions_of(s))[0]
        await _save_conversation(s, session_id, ConversationPhase.ENDED, explored=[_experience("Vendedor")],
                                 deleted=[_experience("Deleted")])

        # WHEN the platform fetches the results
        actual = await s.service.get_results("ext-1")

        # THEN the conversation is completed, with the explored experience as the frontend gets it
        conversation = actual.conversations[0]
        assert conversation.session_id == session_id
        assert conversation.conversation_completed is True
        assert conversation.conversation_conducted_at is not None
        assert [e.experience_title for e in conversation.experiences] == ["Vendedor"]
        assert conversation.experiences[0].top_skills[0].preferredLabel == "atender a los clientes"

    @pytest.mark.asyncio
    async def test_conversations_in_the_order_of_the_sessions(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user with a completed conversation, then a newer session (newest first in the preferences)
        await s.service.create_user(_request())
        user_id = (await s.users.find_by_external_id("ext-1")).user_id
        preferences = await s.user_preferences.get_user_preference_by_user_id(user_id)
        await _save_conversation(s, preferences.sessions[0], ConversationPhase.ENDED, [_experience("Vendedor")])
        await s.user_preferences.update_user_preference(user_id, UserPreferencesRepositoryUpdateRequest(
            sessions=[preferences.sessions[0] + 1] + preferences.sessions))

        # WHEN the platform fetches the results
        actual = await s.service.get_results("ext-1")

        # THEN the new conversation does not hide the completed one
        assert [c.conversation_completed for c in actual.conversations] == [False, True]

    @pytest.mark.asyncio
    async def test_other_users_conversations_are_not_read(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN two users, the other one with a completed conversation
        await s.service.create_user(_request())
        await s.service.create_user(_request(external_id="ext-2", email="other@example.com"))
        await _save_conversation(s, (await _sessions_of(s, "ext-2"))[0], ConversationPhase.ENDED,
                                 [_experience("Vendedor")])

        # WHEN the results of the first one are fetched
        actual = await s.service.get_results("ext-1")

        # THEN they only have the first one's conversation
        assert [c.session_id for c in actual.conversations] == await _sessions_of(s)
        assert actual.conversations[0].experiences == []

    @pytest.mark.asyncio
    async def test_not_started_conversation_is_not_saved(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user whose conversation has no state yet
        await s.service.create_user(_request())
        session_id = (await _sessions_of(s))[0]

        # WHEN the platform fetches the results
        actual = await s.service.get_results("ext-1")

        # THEN the conversation is reported as not started, and reading it did not create a state
        assert actual.conversations[0].conversation_completed is False
        assert await s.state_store.get_state(session_id) is None

    @pytest.mark.asyncio
    async def test_failed_read_does_not_overwrite_the_conversation(self, setup: Awaitable[_Setup],
                                                                   mocker: pytest_mock.MockerFixture):
        s = await setup
        # GIVEN a user who finished their conversation
        await s.service.create_user(_request())
        session_id = (await _sessions_of(s))[0]
        await _save_conversation(s, session_id, ConversationPhase.ENDED, explored=[_experience("Vendedor")])
        # AND reading the state fails (the store logs it and returns None)
        read = mocker.patch.object(s.state_store, "get_state", return_value=None)

        # WHEN the platform fetches the results
        await s.service.get_results("ext-1")

        # THEN the saved conversation is left as it was
        mocker.stop(read)
        state = await s.state_store.get_state(session_id)
        assert state.agent_director_state.current_phase == ConversationPhase.ENDED
        assert [e.experience_title for e in state.explore_experiences_director_state.explored_experiences] == ["Vendedor"]

    @pytest.mark.asyncio
    async def test_unknown_user(self, setup: Awaitable[_Setup]):
        s = await setup
        with pytest.raises(ExternalUserNotFoundError):
            await s.service.get_results("ext-1")

    @pytest.mark.asyncio
    async def test_user_without_an_account_yet(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user left half-created (the record exists, the Firebase account does not)
        now = get_now()
        await s.users.insert(ExternalUser(external_id="ext-1", email="person@example.com",
                                          created_at=now, updated_at=now))

        with pytest.raises(ExternalUserNotFoundError):
            await s.service.get_results("ext-1")


class TestConversationCompletedWebhook:
    @pytest.mark.asyncio
    async def test_the_platform_gets_the_results_when_the_conversation_is_completed(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user created with a webhook, who finished their conversation with one experience
        await s.service.create_user(_webhook_request())
        session_id = (await _sessions_of(s))[0]
        await _save_conversation(s, session_id, ConversationPhase.ENDED, explored=[_experience("Cajera")])
        # AND the platform's server, which takes every notification
        received = []

        def _platform(request: httpx.Request) -> httpx.Response:
            received.append(request)
            return httpx.Response(200)

        notifier = WebhookNotifier(users=s.users, deliveries=WebhookDeliveryRepository(s.db),
                                   events=[ConversationCompleted(s.service.get_results)],
                                   http_client=httpx.AsyncClient(transport=httpx.MockTransport(_platform)),
                                   enabled=True, url_origins=[_PARTNER_API_ORIGIN])

        # WHEN the end of the conversation is emitted, as the conversation service does, and then sent
        user_id = (await s.users.find_by_external_id("ext-1")).user_id
        delivery_id = await notifier.emit(WebhookEvent.CONVERSATION_COMPLETED, user_id,
                                          ConversationCompleted.event_ref(session_id))
        await notifier.attempt()

        # THEN the platform decrypts the notification of that conversation, with the same results as the endpoint
        _, plaintext = decrypt(received[0].content.decode("ascii"), _WEBHOOK_SECRET)
        actual = WebhookNotification.model_validate_json(plaintext)
        assert actual.external_id == "ext-1"
        assert actual.data["session_id"] == session_id
        assert actual.data["results"] == (await s.service.get_results("ext-1")).model_dump(mode="json")
        assert actual.data["results"]["conversations"][0]["experiences"][0]["experience_title"] == "Cajera"
        assert (await WebhookDeliveryRepository(s.db).find_by_id(delivery_id)).status == DeliveryStatus.DELIVERED


class TestGetUserId:
    @pytest.mark.asyncio
    async def test_user_id_of_a_created_user(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user the platform created
        await s.service.create_user(_request())

        # WHEN the user id is asked for the external id
        actual = await s.service.get_user_id("ext-1")

        # THEN it is the id of the Firebase account of the user
        assert actual == s.firebase.get_user_by_email("person@example.com").uid

    @pytest.mark.asyncio
    async def test_unknown_user(self, setup: Awaitable[_Setup]):
        s = await setup
        with pytest.raises(ExternalUserNotFoundError):
            await s.service.get_user_id("ext-1")

    @pytest.mark.asyncio
    async def test_user_without_an_account_yet(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a user left half-created (the record exists, the Firebase account does not)
        now = get_now()
        await s.users.insert(ExternalUser(external_id="ext-1", email="person@example.com",
                                          created_at=now, updated_at=now))

        with pytest.raises(ExternalUserNotFoundError):
            await s.service.get_user_id("ext-1")
