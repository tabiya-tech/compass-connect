import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Awaitable
from unittest.mock import AsyncMock

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.agent.skill_linker.linker import ISkillLinker
from app.agent.welcome_agent import WelcomeAgent
from app.channels.observability import ChannelOperation
from app.channels.repository import ChannelStateRepository
from app.channels.service import ChannelGatewayService, ChannelSkillLinkingError, ChannelUserNotFoundError, \
    get_channel_client_id
from app.channels.types import Channel, IncomingMessage
from app.context_vars import channel_ctx_var, channel_operation_ctx_var
from app.conversation_flows.skills import LinkPendingResult
from app.conversations.constants import MAX_MESSAGE_LENGTH
from app.conversations.experience.service import IExperienceService
from app.conversations.service import ConversationAlreadyConcludedError, IConversationService
from app.i18n.translation_service import t
from app.conversations.types import ConversationMessage, ConversationMessageSender, ConversationMessageType, \
    ConversationPhaseResponse, ConversationResponse, CurrentConversationPhaseResponse, QuickReplyOption
from app.metrics.services.service import IMetricsService
from app.metrics.types import BotConversationInitializedEvent, BotUserAccountCreatedEvent, UserAccountCreatedEvent
from app.server_dependencies.database_collections import Collections
from app.users.preferences_service import UserPreferencesService
from app.users.plain_personal_data.service import IPlainPersonalDataService
from app.users.repositories import UserPreferenceRepository
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from common_libs.time_utilities import get_now

_DEFAULT_LANGUAGE = "en-US"


@dataclass
class _Setup:
    service: ChannelGatewayService
    db: AsyncIOMotorDatabase
    user_preferences: UserPreferenceRepository
    metrics_service: AsyncMock
    conversation_service: AsyncMock
    experience_service: AsyncMock
    skill_linker: AsyncMock


@pytest.fixture(scope="function")
async def setup(in_memory_application_database: Awaitable[AsyncIOMotorDatabase],
                setup_application_config) -> _Setup:
    # the metric events and the messages read the application config
    db = await in_memory_application_database
    user_preferences = UserPreferenceRepository(db)
    metrics_service = AsyncMock(spec=IMetricsService)
    # a conversation with no messages yet, that replies with a text message
    conversation_service = AsyncMock(spec=IConversationService)
    conversation_service.get_history_by_session_id.return_value = _response()
    conversation_service.send.return_value = _response(_compass_message("Compass reply"))
    experience_service = AsyncMock(spec=IExperienceService)
    experience_service.link_pending_skills.return_value = LinkPendingResult()
    skill_linker = AsyncMock(spec=ISkillLinker)
    plain_personal_data_service = AsyncMock(spec=IPlainPersonalDataService)
    plain_personal_data_service.get.return_value = None
    service = ChannelGatewayService(
        user_preferences_repository=user_preferences,
        user_preferences_service=UserPreferencesService(user_preferences, metrics_service),
        conversation_service=conversation_service,
        experience_service=experience_service,
        skill_linker=skill_linker,
        plain_personal_data_service=plain_personal_data_service,
        channel_state_repository=ChannelStateRepository(db),
        metrics_service=metrics_service,
        default_language=_DEFAULT_LANGUAGE,
    )
    return _Setup(service, db, user_preferences, metrics_service, conversation_service, experience_service,
                  skill_linker)


def _text(key: str, **kwargs) -> str:
    """ A text of the bot, in the language of the user (set by the service). """
    return t("messages", f"channels.{key}", **kwargs)


def _compass_message(text: str, **kwargs) -> ConversationMessage:
    return ConversationMessage(message_id="message-id", message=text, sent_at=get_now(),
                               sender=ConversationMessageSender.COMPASS, **kwargs)


def _bws_message(task_id: str = "0") -> ConversationMessage:
    return _compass_message("Question 1 of 8\nA. Analysing data\nB. Helping people\nC. Repairing machines",
                            message_type=ConversationMessageType.BWS_TASK,
                            metadata={"task_id": task_id, "task_number": int(task_id) + 1, "total_tasks": 8,
                                      "alternatives": [{"wa_id": "wa.a", "label": "Analysing data"},
                                                       {"wa_id": "wa.b", "label": "Helping people"},
                                                       {"wa_id": "wa.c", "label": "Repairing machines"}]})


def _response(*messages: ConversationMessage, completed: bool = False,
              pending_skills: list[str] | None = None) -> ConversationResponse:
    return ConversationResponse(messages=list(messages), conversation_completed=completed,
                                experiences_pending_skills=pending_skills or [],
                                current_phase=ConversationPhaseResponse(
                                    percentage=0, phase=CurrentConversationPhaseResponse.INTRO))


def _message(channel_user_id: str, text: str | None = None, command: str | None = None,
             channel: Channel = Channel.TELEGRAM) -> IncomingMessage:
    return IncomingMessage(channel=channel, channel_user_id=channel_user_id, text=text, command=command)


async def _count_users(db: AsyncIOMotorDatabase, channel_user_id: str) -> int:
    return await db.get_collection(Collections.USER_PREFERENCES).count_documents({"channel_user_id": channel_user_id})


@pytest.mark.asyncio
class TestInitializeConversation:
    async def test_creates_an_anonymous_user_with_preferences_and_a_session(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user who never talked to Compass
        given_channel_user_id = "100200300"

        # WHEN the bot initializes their conversation
        await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)

        # THEN a Compass user is linked to the Telegram user
        actual = await s.user_preferences.get_user_preference_by_channel_user_id(Channel.TELEGRAM,
                                                                                 given_channel_user_id)
        assert actual is not None
        actual_user_id, actual_preferences = actual
        assert actual_user_id
        assert actual_preferences.channel == Channel.TELEGRAM.value
        assert actual_preferences.channel_user_id == given_channel_user_id
        # AND the user is anonymous: no invitation code
        assert actual_preferences.invitation_code is None
        # AND the terms are accepted for the user
        assert actual_preferences.accepted_tc is not None
        assert actual_preferences.sensitive_personal_data_requirement == \
               SensitivePersonalDataRequirement.NOT_AVAILABLE.value
        # AND the user has the default language, the client id of the channel and one session
        assert actual_preferences.language == _DEFAULT_LANGUAGE
        assert actual_preferences.client_id == get_channel_client_id(Channel.TELEGRAM)
        assert len(actual_preferences.sessions) == 1
        # AND the account creation is recorded, as an account and as a bot account, on the telegram channel
        actual_events = [call.args[0] for call in s.metrics_service.record_event.await_args_list]
        assert [type(event) for event in actual_events] == [UserAccountCreatedEvent, BotUserAccountCreatedEvent,
                                                            BotConversationInitializedEvent]
        assert all(event.channel == Channel.TELEGRAM.value for event in actual_events)
        # AND the initialization is recorded for a new user
        assert actual_events[2].is_new_user is True

    async def test_returns_only_the_welcome_message(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user who never talked to Compass

        # WHEN the bot initializes their conversation
        actual_messages = await s.service.initialize_conversation(Channel.TELEGRAM, "100200300")

        # THEN the bot gets only the welcome message of the web app, without choices
        assert len(actual_messages) == 1
        assert actual_messages[0].text == WelcomeAgent.get_first_encounter_message(_DEFAULT_LANGUAGE)
        assert actual_messages[0].choices == []

    async def test_repeat_calls_reuse_the_same_user_and_session(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation was initialized
        given_channel_user_id = "100200300"
        await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)
        given_user_id, given_preferences = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.TELEGRAM, given_channel_user_id)

        # WHEN the bot initializes their conversation again
        await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)

        # THEN the same Compass user and session are used
        actual_user_id, actual_preferences = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.TELEGRAM, given_channel_user_id)
        assert actual_user_id == given_user_id
        assert actual_preferences.sessions == given_preferences.sessions
        # AND the date the terms were accepted does not change
        assert actual_preferences.accepted_tc == given_preferences.accepted_tc
        # AND no other user is created
        assert await _count_users(s.db, given_channel_user_id) == 1
        # AND the second initialization is recorded for a returning user, with no new account
        actual_events = [call.args[0] for call in s.metrics_service.record_event.await_args_list]
        assert sum(isinstance(event, BotUserAccountCreatedEvent) for event in actual_events) == 1
        assert isinstance(actual_events[-1], BotConversationInitializedEvent)
        assert actual_events[-1].user_id == given_user_id
        assert actual_events[-1].channel == Channel.TELEGRAM.value
        assert actual_events[-1].is_new_user is False

    async def test_concurrent_calls_create_one_user(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user who never talked to Compass
        given_channel_user_id = "100200300"

        # WHEN the bot initializes their conversation twice at the same time
        await asyncio.gather(s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id),
                             s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id))

        # THEN only one Compass user is created
        assert await _count_users(s.db, given_channel_user_id) == 1

    async def test_the_same_id_on_another_channel_is_another_user(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation was initialized
        given_channel_user_id = "100200300"
        await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)

        # WHEN a WhatsApp user with the same id starts a conversation
        await s.service.initialize_conversation(Channel.WHATSAPP, given_channel_user_id)

        # THEN they get their own Compass user
        actual_telegram_user_id, _ = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.TELEGRAM, given_channel_user_id)
        actual_whatsapp_user_id, _ = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.WHATSAPP, given_channel_user_id)
        assert actual_telegram_user_id != actual_whatsapp_user_id

    async def test_accepts_the_terms_of_a_user_created_without_them(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose preferences have no accepted terms
        given_channel_user_id = "100200300"
        await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)
        given_user_id, _ = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.TELEGRAM, given_channel_user_id)
        await s.db.get_collection(Collections.USER_PREFERENCES).update_one({"user_id": given_user_id},
                                                                          {"$set": {"accepted_tc": None}})

        # WHEN the bot initializes their conversation again
        actual_messages = await s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id)

        # THEN the terms are accepted for the user
        _, actual_preferences = await s.user_preferences.get_user_preference_by_channel_user_id(
            Channel.TELEGRAM, given_channel_user_id)
        assert actual_preferences.accepted_tc is not None
        # AND the bot gets only the welcome message
        assert len(actual_messages) == 1


async def _initialize(s: _Setup, channel_user_id: str = "100200300") -> tuple[str, int]:
    """
    Initialize the conversation of a Telegram user, and start it with a first turn.

    :return: the Compass user id and the active session id
    """
    await s.service.initialize_conversation(Channel.TELEGRAM, channel_user_id)
    user_id, preferences = await s.user_preferences.get_user_preference_by_channel_user_id(Channel.TELEGRAM,
                                                                                           channel_user_id)
    return user_id, preferences.sessions[0]


def _started(s: _Setup):
    """ The conversation already has messages. """
    s.conversation_service.get_history_by_session_id.return_value = _response(_compass_message("Welcome"))


@pytest.mark.asyncio
class TestHandleSentMessage:
    async def test_sends_the_text_to_the_conversation_of_the_active_session(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        # AND Compass replies with a message and quick replies
        s.conversation_service.send.return_value = _response(
            _compass_message("Tell me more", quick_reply_options=[QuickReplyOption(label="Yes")]))

        # WHEN the user sends a text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="I sell vegetables"))

        # THEN the text is sent to the conversation of the active session
        s.conversation_service.send.assert_awaited_once_with(given_user_id, given_session_id, "I sell vegetables",
                                                             clear_memory=False, filter_pii=False)
        # AND the bot gets the reply of Compass with its quick replies as choices
        assert [(m.text, m.choices) for m in actual_messages] == [("Tell me more", ["Yes"])]

    async def test_first_text_runs_the_first_turn_before(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation was initialized, and has no messages yet
        given_user_id, given_session_id = await _initialize(s)

        # WHEN the user sends their first text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Hi"))

        # THEN the first turn runs with no input, like in the web app, and then the text is sent
        assert [c.args for c in s.conversation_service.send.await_args_list] == [
            (given_user_id, given_session_id, ""), (given_user_id, given_session_id, "Hi")]
        # AND the bot gets only the reply to the text, the welcome message was already sent
        assert [m.text for m in actual_messages] == ["Compass reply"]

    async def test_too_long_text_is_not_sent(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)
        given_message = _message("100200300", text="hi")
        # AND a text longer than the maximum (the route rejects it already, the service checks it again)
        given_message.text = "a" * (MAX_MESSAGE_LENGTH + 1)

        # WHEN the user sends it
        actual_messages = await s.service.handle_sent_message(given_message)

        # THEN the text is not sent to the conversation
        s.conversation_service.send.assert_not_awaited()
        # AND the user is told it is too long
        assert [m.text for m in actual_messages] == [_text("messageTooLong", max_length=MAX_MESSAGE_LENGTH)]

    async def test_empty_text_is_not_sent(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends a message with neither text nor command
        actual_messages = await s.service.handle_sent_message(_message("100200300"))

        # THEN nothing is sent to the conversation, and the user is told what to do
        s.conversation_service.send.assert_not_awaited()
        assert [m.text for m in actual_messages] == [_text("emptyMessage")]

    async def test_messages_of_a_user_are_handled_one_at_a_time(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)
        # AND a conversation turn that takes some time
        given_running = 0
        actual_max_running = 0

        async def _slow_send(*_args, **_kwargs):
            nonlocal given_running, actual_max_running
            given_running += 1
            actual_max_running = max(actual_max_running, given_running)
            await asyncio.sleep(0.05)
            given_running -= 1
            return _response(_compass_message("Compass reply"))

        s.conversation_service.send.side_effect = _slow_send

        # WHEN the user sends two messages at the same time
        await asyncio.gather(s.service.handle_sent_message(_message("100200300", text="one")),
                             s.service.handle_sent_message(_message("100200300", text="two")))

        # THEN the two turns ran one after the other
        assert s.conversation_service.send.await_count == 2
        assert actual_max_running == 1


@pytest.mark.asyncio
class TestLinkPendingSkills:
    async def test_links_the_pending_skills_when_the_conversation_completes(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        # AND a turn that completes the conversation, with an experience still waiting for its skills
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])

        # WHEN the user sends the last text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN the skills of the session are linked once, with the linker of the deployment
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_session_id, s.skill_linker
        )
        # AND the bot gets the closing messages
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    @pytest.mark.parametrize("given_completed, given_pending_skills", [
        pytest.param(False, ["exp_1"], id="the conversation goes on"),
        pytest.param(True, [], id="nothing is pending"),
    ])
    async def test_does_not_link_otherwise(self, setup: Awaitable[_Setup], given_completed: bool,
                                           given_pending_skills: list[str]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)
        # AND a turn that does not both complete the conversation and leave skills pending
        s.conversation_service.send.return_value = _response(_compass_message("Compass reply"),
                                                             completed=given_completed,
                                                             pending_skills=given_pending_skills)

        # WHEN the user sends a text
        await s.service.handle_sent_message(_message("100200300", text="I sell vegetables"))

        # THEN no skills are linked
        s.experience_service.link_pending_skills.assert_not_awaited()

    async def test_user_gets_the_closing_message_when_linking_fails(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose last turn completes the conversation and leaves an experience pending
        await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])
        # AND linking the skills fails
        s.experience_service.link_pending_skills.side_effect = RuntimeError("the state cannot be read")

        # WHEN the user sends the last text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN the bot still gets the closing messages, not an error
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    async def test_retries_once_and_does_not_report_when_retry_succeeds(self, setup: Awaitable[_Setup], mocker):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose last turn completes the conversation and leaves an experience pending
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])
        # AND the first linking pass fails for one experience, then the retry succeeds
        s.experience_service.link_pending_skills.side_effect = [
            LinkPendingResult(failed_uuids=("u1",)),
            LinkPendingResult(linked_uuids=("u1",)),
        ]

        # WHEN the user sends the last text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN linking was retried once
        assert s.experience_service.link_pending_skills.await_count == 2
        assert all(call.args == (given_user_id, given_session_id, s.skill_linker)
                   for call in s.experience_service.link_pending_skills.await_args_list)
        # AND no error is reported to Sentry
        given_capture_exception.assert_not_called()
        # AND the bot gets the closing messages
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    async def test_retries_once_and_reports_gateway_error_when_retry_also_fails(self, setup: Awaitable[_Setup],
                                                                                mocker):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose last turn completes the conversation and leaves an experience pending
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])
        # AND both linking passes fail for one experience
        s.experience_service.link_pending_skills.side_effect = [
            LinkPendingResult(failed_uuids=("u1",)),
            LinkPendingResult(failed_uuids=("u1",)),
        ]

        # WHEN the user sends the last text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN linking was attempted twice
        assert s.experience_service.link_pending_skills.await_count == 2
        assert all(call.args == (given_user_id, given_session_id, s.skill_linker)
                   for call in s.experience_service.link_pending_skills.await_args_list)
        # AND a ChannelSkillLinkingError is reported to Sentry once
        given_capture_exception.assert_called_once()
        actual_error = given_capture_exception.call_args.args[0]
        assert isinstance(actual_error, ChannelSkillLinkingError)
        # AND the bot still gets the closing messages
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    async def test_reports_gateway_error_when_failed_experience_is_in_progress_on_retry(self, setup: Awaitable[_Setup],
                                                                                       mocker):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose last turn completes the conversation and leaves an experience pending
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])
        # AND the first pass fails for an experience, then the retry reports it as still in progress
        s.experience_service.link_pending_skills.side_effect = [
            LinkPendingResult(failed_uuids=("u1",)),
            LinkPendingResult(in_progress_uuids=("u1",)),
        ]

        # WHEN the user sends the last text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN linking was attempted twice
        assert s.experience_service.link_pending_skills.await_count == 2
        assert all(call.args == (given_user_id, given_session_id, s.skill_linker)
                   for call in s.experience_service.link_pending_skills.await_args_list)
        # AND a ChannelSkillLinkingError is reported to Sentry once
        given_capture_exception.assert_called_once()
        actual_error = given_capture_exception.call_args.args[0]
        assert isinstance(actual_error, ChannelSkillLinkingError)
        # AND the bot still gets the closing messages
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    async def test_warns_without_reporting_when_unrelated_experience_is_in_progress(self, setup: Awaitable[_Setup],
                                                                                    mocker,
                                                                                    caplog: pytest.LogCaptureFixture):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose last turn completes the conversation and leaves an experience pending
        await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_compass_message("Goodbye"), completed=True,
                                                             pending_skills=["exp_1"])
        # AND linking reports an experience in progress with no initial failure
        s.experience_service.link_pending_skills.return_value = LinkPendingResult(in_progress_uuids=("u2",))

        # WHEN the user sends the last text
        with caplog.at_level(logging.WARNING):
            actual_messages = await s.service.handle_sent_message(_message("100200300", text="That is all"))

        # THEN linking was attempted once and no error is reported to Sentry
        s.experience_service.link_pending_skills.assert_awaited_once()
        given_capture_exception.assert_not_called()
        # AND a warning is logged for the in-progress experience
        assert "u2" in caplog.text
        # AND the bot still gets the closing messages
        assert [m.text for m in actual_messages] == ["Goodbye", _text("conversationCompleted")]

    async def test_follow_up_text_on_concluded_conversation_recovers_pending_skills(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation is already concluded
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        s.conversation_service.send.side_effect = ConversationAlreadyConcludedError(given_session_id)

        # WHEN the user sends a follow-up text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Hello again"))

        # THEN pending skill linking is attempted for that session
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_session_id, s.skill_linker
        )
        # AND the user still gets the concluded message
        assert [m.text for m in actual_messages] == [_text("conversationConcluded")]

    async def test_follow_up_text_on_concluded_conversation_returns_concluded_when_linking_fails(
            self, setup: Awaitable[_Setup], mocker):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose conversation is already concluded
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        s.conversation_service.send.side_effect = ConversationAlreadyConcludedError(given_session_id)
        # AND pending skill linking raises an exception
        given_error = RuntimeError("linking unavailable")
        s.experience_service.link_pending_skills.side_effect = given_error

        # WHEN the user sends a follow-up text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Hello again"))

        # THEN pending skill linking was attempted
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_session_id, s.skill_linker
        )
        # AND the failure is reported to Sentry
        given_capture_exception.assert_called_once_with(given_error)
        # AND the user still gets the concluded message
        assert [m.text for m in actual_messages] == [_text("conversationConcluded")]

    async def test_start_on_concluded_session_with_pending_skills_links_skills(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose session is concluded with pending skills
        given_user_id, given_session_id = await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Goodbye"), completed=True, pending_skills=["exp_1"]
        )

        # WHEN the user sends /start
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/start"))

        # THEN pending skills are linked for that session
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_session_id, s.skill_linker
        )
        # AND the user gets the welcome back message
        assert [m.text for m in actual_messages] == [_text("welcomeBack")]

    @pytest.mark.parametrize("given_completed, given_pending_skills", [
        pytest.param(False, ["exp_1"], id="active session with pending skills"),
        pytest.param(True, [], id="concluded session with no pending skills"),
    ])
    async def test_start_does_not_link_skills_when_not_needed(self, setup: Awaitable[_Setup], given_completed: bool,
                                                              given_pending_skills: list[str]):
        s = await setup
        # GIVEN a Telegram user whose session does not need skill recovery
        await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Hello"), completed=given_completed, pending_skills=given_pending_skills
        )

        # WHEN the user sends /start
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/start"))

        # THEN no skills are linked
        s.experience_service.link_pending_skills.assert_not_awaited()
        # AND the user gets the welcome back message
        assert [m.text for m in actual_messages] == [_text("welcomeBack")]

    async def test_report_on_concluded_session_with_pending_skills_links_skills(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose session is concluded with pending skills
        given_user_id, given_session_id = await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Goodbye"), completed=True, pending_skills=["exp_1"]
        )

        # WHEN the user sends /report
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/report"))

        # THEN pending skills are linked for that session
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_session_id, s.skill_linker
        )
        # AND the user still gets the report not available message
        assert [m.text for m in actual_messages] == [_text("reportNotAvailable")]

    async def test_report_on_active_session_does_not_link_skills(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose session is still active
        await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Hello"), completed=False, pending_skills=["exp_1"]
        )

        # WHEN the user sends /report
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/report"))

        # THEN no skills are linked
        s.experience_service.link_pending_skills.assert_not_awaited()
        assert [m.text for m in actual_messages] == [_text("reportNotAvailable")]

    async def test_restart_on_concluded_session_with_pending_skills_links_old_session_first(
            self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose session is concluded with pending skills
        given_user_id, given_old_session_id = await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Goodbye"), completed=True, pending_skills=["exp_1"]
        )
        s.conversation_service.send.return_value = _response(_compass_message("Welcome"))
        call_order: list[str] = []

        async def _track_link(*_args, **_kwargs):
            call_order.append("link_pending_skills")
            return LinkPendingResult()

        async def _track_send(*_args, **_kwargs):
            call_order.append("send")
            return _response(_compass_message("Welcome"))

        s.experience_service.link_pending_skills.side_effect = _track_link
        s.conversation_service.send.side_effect = _track_send

        # WHEN the user sends /restart
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/restart"))

        # THEN pending skills are linked for the old session before the new session starts
        s.experience_service.link_pending_skills.assert_awaited_once_with(
            given_user_id, given_old_session_id, s.skill_linker
        )
        assert call_order == ["link_pending_skills", "send"]
        # AND the user has a new active session different from the old one
        _, actual_preferences = await s.user_preferences.get_user_preference_by_channel_user_id(Channel.TELEGRAM,
                                                                                                "100200300")
        assert actual_preferences.sessions[0] != given_old_session_id
        assert actual_preferences.sessions[1] == given_old_session_id
        assert [m.text for m in actual_messages] == ["Welcome"]

    async def test_restart_on_active_session_does_not_link_skills(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose session is still active
        await _initialize(s)
        s.conversation_service.get_history_by_session_id.return_value = _response(
            _compass_message("Hello"), completed=False, pending_skills=["exp_1"]
        )
        s.conversation_service.send.return_value = _response(_compass_message("Welcome"))

        # WHEN the user sends /restart
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/restart"))

        # THEN no skills are linked
        s.experience_service.link_pending_skills.assert_not_awaited()
        assert [m.text for m in actual_messages] == ["Welcome"]

    @pytest.mark.parametrize("given_command, expected_reply", [
        pytest.param("/report", lambda: [_text("reportNotAvailable")], id="report"),
        pytest.param("/restart", lambda: ["Welcome"], id="restart"),
    ])
    async def test_history_failure_during_recovery_check_reports_and_does_not_block_command(
            self, setup: Awaitable[_Setup], mocker, given_command: str, expected_reply):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose session history cannot be loaded
        await _initialize(s)
        given_error = RuntimeError("history unavailable")
        s.conversation_service.get_history_by_session_id.side_effect = given_error
        s.conversation_service.send.return_value = _response(_compass_message("Welcome"))

        # WHEN the user sends /report or /restart
        actual_messages = await s.service.handle_sent_message(_message("100200300", command=given_command))

        # THEN the error is reported to Sentry
        given_capture_exception.assert_called_once_with(given_error)
        # AND no skills are linked
        s.experience_service.link_pending_skills.assert_not_awaited()
        # AND the command still succeeds
        assert [m.text for m in actual_messages] == expected_reply()


@pytest.mark.asyncio
class TestCommands:
    async def test_start_runs_the_first_turn_of_a_new_conversation(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation has no messages yet
        given_user_id, given_session_id = await _initialize(s)
        # AND the first turn replies with the welcome message and quick replies
        s.conversation_service.send.return_value = _response(
            _compass_message("Welcome", quick_reply_options=[QuickReplyOption(label="Let's start")]))

        # WHEN the user sends /start
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/start"))

        # THEN the first turn runs with no input
        s.conversation_service.send.assert_awaited_once_with(given_user_id, given_session_id, "",
                                                             clear_memory=False, filter_pii=False)
        # AND the bot gets the welcome message with its choices
        assert [(m.text, m.choices) for m in actual_messages] == [("Welcome", ["Let's start"])]

    @pytest.mark.parametrize("given_command", ["/start", "/START", "/start@CompassBot"])
    async def test_start_resumes_a_started_conversation(self, setup: Awaitable[_Setup], given_command: str):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends /start
        actual_messages = await s.service.handle_sent_message(_message("100200300", command=given_command))

        # THEN nothing is sent to the conversation
        s.conversation_service.send.assert_not_awaited()
        # AND the user is told to continue where they left off
        assert [m.text for m in actual_messages] == [_text("welcomeBack")]

    async def test_restart_starts_a_new_session(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        given_user_id, given_session_id = await _initialize(s)
        _started(s)
        # AND the first turn of a conversation replies with the welcome message
        s.conversation_service.send.return_value = _response(_compass_message("Welcome"))

        # WHEN the user sends /restart
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/restart"))

        # THEN the user has a new active session, and keeps the previous one
        _, actual_preferences = await s.user_preferences.get_user_preference_by_channel_user_id(Channel.TELEGRAM,
                                                                                                "100200300")
        assert len(actual_preferences.sessions) == 2
        actual_session_id = actual_preferences.sessions[0]
        assert actual_preferences.sessions[1] == given_session_id
        # AND the first turn of the new session runs
        s.conversation_service.send.assert_awaited_once_with(given_user_id, actual_session_id, "",
                                                             clear_memory=False, filter_pii=False)
        assert [m.text for m in actual_messages] == ["Welcome"]

        # WHEN the user then sends a text
        s.conversation_service.send.reset_mock()
        await s.service.handle_sent_message(_message("100200300", text="Hi"))

        # THEN it is sent to the new session
        assert s.conversation_service.send.await_args.args[1] == actual_session_id

    async def test_report_is_not_available_yet(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends /report
        actual_messages = await s.service.handle_sent_message(_message("100200300", command="/report"))

        # THEN the user is told the report is not available yet
        s.conversation_service.send.assert_not_awaited()
        assert [m.text for m in actual_messages] == [_text("reportNotAvailable")]
        assert actual_messages[0].document is None

    @pytest.mark.parametrize("given_command", ["/help", "/unknown"])
    async def test_help_and_unknown_commands_send_the_help(self, setup: Awaitable[_Setup], given_command: str):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends /help, or a command the bot does not know
        actual_messages = await s.service.handle_sent_message(_message("100200300", command=given_command))

        # THEN the user gets the help text
        s.conversation_service.send.assert_not_awaited()
        assert [m.text for m in actual_messages] == [_text("help")]


@pytest.mark.asyncio
class TestBwsTasks:
    async def _given_an_open_bws_task(self, s: _Setup):
        await _initialize(s)
        _started(s)
        s.conversation_service.send.return_value = _response(_bws_message())
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Ready"))
        s.conversation_service.send.reset_mock()
        s.conversation_service.send.return_value = _response(_compass_message("Next question"))
        return actual_messages

    async def test_a_bws_task_is_answered_with_two_letters(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN Compass asks a BWS task
        # THEN the bot gets the task with the "most" prompt and the letters as choices
        actual_task_messages = await self._given_an_open_bws_task(s)
        assert len(actual_task_messages) == 1
        assert actual_task_messages[0].text.endswith(_text("bwsMostPrompt"))
        assert actual_task_messages[0].choices == ["A", "B", "C"]

        # WHEN the user picks B as the most liked
        actual_most_messages = await s.service.handle_sent_message(_message("100200300", text="b"))

        # THEN nothing is sent to the conversation yet
        s.conversation_service.send.assert_not_awaited()
        # AND the user is asked for the least liked, among the other letters
        assert [(m.text, m.choices) for m in actual_most_messages] == [(_text("bwsLeastPrompt"), ["A", "C"])]

        # WHEN the user picks C as the least liked
        actual_least_messages = await s.service.handle_sent_message(_message("100200300", text="C"))

        # THEN the answer is sent to the conversation in the JSON format of the backend
        actual_input = s.conversation_service.send.await_args.args[2]
        assert json.loads(actual_input) == {"type": "bws_response", "task_id": "0", "best": "wa.b", "worst": "wa.c"}
        # AND the bot gets the next reply of Compass
        assert [m.text for m in actual_least_messages] == ["Next question"]

        # WHEN the user then sends a letter, without an open BWS task
        s.conversation_service.send.reset_mock()
        await s.service.handle_sent_message(_message("100200300", text="A"))

        # THEN it is sent as text
        assert s.conversation_service.send.await_args.args[2] == "A"

    @pytest.mark.parametrize("given_answers, expected_prompt_key, expected_choices", [
        (["F"], "bwsMostPrompt", ["A", "B", "C"]),
        (["B", "F"], "bwsLeastPrompt", ["A", "C"]),
        (["B", "B"], "bwsLeastPrompt", ["A", "C"]),
    ], ids=["not an option as most", "not an option as least", "the same option as least"])
    async def test_an_invalid_letter_is_asked_again(self, setup: Awaitable[_Setup], given_answers: list[str],
                                                    expected_prompt_key: str, expected_choices: list[str]):
        s = await setup
        # GIVEN Compass asks a BWS task
        await self._given_an_open_bws_task(s)

        # WHEN the user answers with a letter that is not a valid option
        actual_messages = []
        for given_answer in given_answers:
            actual_messages = await s.service.handle_sent_message(_message("100200300", text=given_answer))

        # THEN nothing is sent to the conversation
        s.conversation_service.send.assert_not_awaited()
        # AND the user is asked again
        assert [(m.text, m.choices) for m in actual_messages] == [(_text(expected_prompt_key), expected_choices)]

    async def test_an_answer_in_words_is_sent_as_text(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN Compass asks a BWS task
        await self._given_an_open_bws_task(s)

        # WHEN the user answers in their own words
        await s.service.handle_sent_message(_message("100200300", text="Most B, least C"))

        # THEN the text is sent to the conversation as it is, Compass understands it
        assert s.conversation_service.send.await_args.args[2] == "Most B, least C"


@pytest.mark.asyncio
class TestTurnErrors:
    async def test_a_concluded_conversation_is_a_friendly_reply(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation is concluded
        await _initialize(s)
        _started(s)
        s.conversation_service.send.side_effect = ConversationAlreadyConcludedError(1)

        # WHEN the user sends a text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Hi"))

        # THEN the user is told the conversation ended, and what to do
        assert [m.text for m in actual_messages] == [_text("conversationConcluded")]

    async def test_an_unexpected_error_is_a_friendly_reply(self, setup: Awaitable[_Setup], mocker):
        s = await setup
        given_capture_exception = mocker.patch("app.channels.observability.sentry_sdk.capture_exception")
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)
        # AND the conversation turn fails
        s.conversation_service.send.side_effect = Exception("boom")

        # WHEN the user sends a text
        actual_messages = await s.service.handle_sent_message(_message("100200300", text="Hi"))

        # THEN the user is told something went wrong
        assert [m.text for m in actual_messages] == [_text("unexpectedError")]
        # AND the error is reported to Sentry as a gateway error
        given_capture_exception.assert_called_once_with(s.conversation_service.send.side_effect)

    async def test_unknown_channel_user_raises_not_found(self, setup: Awaitable[_Setup]):
        s = await setup
        # GIVEN a Telegram user whose conversation was never initialized
        given_channel_user_id = "100200300"

        # WHEN the user sends a message
        # THEN the user is not found
        with pytest.raises(ChannelUserNotFoundError):
            await s.service.handle_sent_message(_message(given_channel_user_id, text="hi"))
        # AND no user is created
        assert await _count_users(s.db, given_channel_user_id) == 0


@pytest.mark.asyncio
async def test_channel_user_id_is_not_logged(setup: Awaitable[_Setup], caplog: pytest.LogCaptureFixture):
    s = await setup
    # GIVEN a Telegram user id
    given_channel_user_id = "987654321"

    # WHEN the bot initializes the conversation, twice at the same time, and the user sends messages
    # (the mongo driver logs its commands at DEBUG, filters included; only our own logs are checked)
    caplog.set_level(logging.INFO, logger="pymongo")
    with caplog.at_level(logging.DEBUG):
        await asyncio.gather(s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id),
                             s.service.initialize_conversation(Channel.TELEGRAM, given_channel_user_id))
        await s.service.handle_sent_message(_message(given_channel_user_id, text="hi"))
        await s.service.handle_sent_message(_message(given_channel_user_id, command="/report"))

    # THEN the Telegram user id is in none of the logs
    assert given_channel_user_id not in caplog.text


@pytest.mark.asyncio
class TestObservability:
    @pytest.mark.parametrize("given_message, expected_operation", [
        pytest.param(_message("100200300", text="Hi"), ChannelOperation.CONVERSATION_MESSAGE, id="a text"),
        pytest.param(_message("100200300", command="/help"), ChannelOperation.COMMAND, id="a command"),
    ])
    async def test_tags_the_work_with_the_channel_and_the_operation(self, setup: Awaitable[_Setup],
                                                                    given_message: IncomingMessage,
                                                                    expected_operation: ChannelOperation):
        s = await setup
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends a message
        await s.service.handle_sent_message(given_message)

        # THEN the work is tagged with the channel and the operation, for the metrics and Sentry
        assert channel_ctx_var.get() == Channel.TELEGRAM
        assert channel_operation_ctx_var.get() == expected_operation

    async def test_reports_a_slow_turn(self, setup: Awaitable[_Setup], mocker):
        s = await setup
        given_capture_message = mocker.patch("app.channels.observability.sentry_sdk.capture_message")
        # GIVEN turns slower than 10ms are slow
        s.service._slow_turn_threshold_seconds = 0.01
        # AND a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # AND a turn that takes longer
        async def slow_send(*_args, **_kwargs):
            await asyncio.sleep(0.05)
            return _response(_compass_message("Compass reply"))

        s.conversation_service.send.side_effect = slow_send

        # WHEN the user sends a text
        await s.service.handle_sent_message(_message("100200300", text="Hi"))

        # THEN a slow turn is reported to Sentry
        given_capture_message.assert_called_once_with("Slow telegram turn", level="warning")

    async def test_does_not_report_a_fast_turn_or_a_command(self, setup: Awaitable[_Setup], mocker):
        s = await setup
        given_capture_message = mocker.patch("app.channels.observability.sentry_sdk.capture_message")
        # GIVEN a Telegram user whose conversation started
        await _initialize(s)
        _started(s)

        # WHEN the user sends a text answered at once, and a command
        await s.service.handle_sent_message(_message("100200300", text="Hi"))
        await s.service.handle_sent_message(_message("100200300", command="/help"))

        # THEN no slow turn is reported
        given_capture_message.assert_not_called()
