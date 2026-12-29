# pylint: disable=missing-function-docstring  # test names describe each test
from collections.abc import Iterator
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest

from app.ab_testing.config import ABTestConfig, ABTestsConfig
from app.ab_testing.service import IABTestingService, NoOpABTestingService, set_ab_testing_service
from app.ab_testing.types import ABTestAttributes, Assignment
from app.context_vars import user_id_ctx_var
from app.conversation_flows.config.schemas import FlowSpecError
from app.conversation_flows.flow_selector import CLASSIC_ARM, COMPASS_EXPERIENCE_AB_TEST_KEY, \
    ConversationFlowSelector, validate_compass_experience_arms
from app.users.repositories import IUserPreferenceRepository
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from app.users.types import UserPreferences

LITE_FLOW_ID = "compass_lite"
OTHER_FLOW_ID = "compass_lite_breadth_first"
REGION_CONTEXT_ID = "kenya_en"

GIVEN_USER_ID = "user-1"
GIVEN_SESSION_ID = 42
GIVEN_SIGNUP = datetime(2027, 1, 20, tzinfo=timezone.utc)


def _compass_experience(*, enabled: bool = True, default_arm: str = CLASSIC_ARM,
                        arms: dict[str, float] | None = None) -> ABTestsConfig:
    """The A/B test between the current flow and Compass lite."""
    return {COMPASS_EXPERIENCE_AB_TEST_KEY: ABTestConfig(
        enabled=enabled, default_arm=default_arm, arms=arms or {CLASSIC_ARM: 0.5, LITE_FLOW_ID: 0.5})}


def _another_ab_test() -> ABTestsConfig:
    return {"welcome_message": ABTestConfig(default_arm="CONTROL", arms={"CONTROL": 0.5, "FRIENDLY": 0.5})}


def _assignment(arm: str) -> Assignment:
    return Assignment(ab_test_key=COMPASS_EXPERIENCE_AB_TEST_KEY, arm=arm, in_ab_test=True, sticky=False)


def _user_preferences_repository(preferences: UserPreferences | None) -> AsyncMock:
    repository = AsyncMock(spec=IUserPreferenceRepository)
    repository.get_user_preference_by_user_id.return_value = preferences
    return repository


def _preferences() -> UserPreferences:
    return UserPreferences(language="en", accepted_tc=GIVEN_SIGNUP, sessions=[GIVEN_SESSION_ID],
                           sensitive_personal_data_requirement=SensitivePersonalDataRequirement.NOT_REQUIRED)


@pytest.fixture(name="ab_testing_service")
def _ab_testing_service() -> Iterator[AsyncMock]:
    service = AsyncMock(spec=IABTestingService)
    set_ab_testing_service(service)
    yield service
    set_ab_testing_service(NoOpABTestingService())


@pytest.fixture(autouse=True)
def _request_of_the_user() -> Iterator[None]:
    token = user_id_ctx_var.set(GIVEN_USER_ID)
    yield
    user_id_ctx_var.reset(token)


class TestSelectFlowIdWithTheABTestOff:
    """Tests for modes 1 and 2: the flow of the deployment, for everyone."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_ab_tests", [{}, _another_ab_test(), _compass_experience(enabled=False)],
                             ids=["no A/B tests", "only another A/B test", "A/B test disabled"])
    @pytest.mark.parametrize("given_conversation_flow_id", [None, LITE_FLOW_ID])
    async def test_everyone_gets_the_configured_flow(self, ab_testing_service: AsyncMock, given_ab_tests: ABTestsConfig,
                                                     given_conversation_flow_id: str | None):
        # GIVEN a deployment that does not run the A/B test, with or without a conversation flow for everyone
        given_repository = _user_preferences_repository(_preferences())
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id, ab_tests=given_ab_tests,
                                            user_preferences_repository=given_repository)

        # WHEN the flow of a new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the configured flow, or the current flow (None) when there is none
        assert actual_flow_id == given_conversation_flow_id
        # AND the user to be neither looked up nor assigned an arm
        given_repository.get_user_preference_by_user_id.assert_not_awaited()
        ab_testing_service.get_arm.assert_not_awaited()


# BACKEND_CONVERSATION_FLOW_ID set to a flow that is not an arm, so using it by mistake shows
@pytest.mark.parametrize("given_conversation_flow_id", [None, OTHER_FLOW_ID])
class TestSelectFlowIdWithTheABTestOn:
    """Tests for mode 3: the flow of the user's arm."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_arm, expected_flow_id", [(CLASSIC_ARM, None), (LITE_FLOW_ID, LITE_FLOW_ID)])
    async def test_a_participant_gets_the_flow_of_their_arm(self, ab_testing_service: AsyncMock,
                                                            given_conversation_flow_id: str | None, given_arm: str,
                                                            expected_flow_id: str | None):
        # GIVEN the A/B test is on
        given_repository = _user_preferences_repository(_preferences())
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id,
                                            ab_tests=_compass_experience(),
                                            user_preferences_repository=given_repository)
        # AND the user takes part in it, in the given arm
        ab_testing_service.get_arm.return_value = _assignment(given_arm)

        # WHEN the flow of their new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the flow of their arm
        assert actual_flow_id == expected_flow_id
        # AND the arm to be the one of the user of the request, with their session and signup time
        given_repository.get_user_preference_by_user_id.assert_awaited_once_with(GIVEN_USER_ID)
        ab_testing_service.get_arm.assert_awaited_once_with(
            COMPASS_EXPERIENCE_AB_TEST_KEY,
            ABTestAttributes(user_id=GIVEN_USER_ID, session_id=GIVEN_SESSION_ID, signed_up_at=GIVEN_SIGNUP),
            fallback_arm=CLASSIC_ARM)

    @pytest.mark.asyncio
    async def test_a_user_outside_the_ab_test_gets_the_current_flow_whatever_the_default_arm(
            self, ab_testing_service: AsyncMock, given_conversation_flow_id: str | None):
        # GIVEN an A/B test whose default arm is Compass lite
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id,
                                            ab_tests=_compass_experience(default_arm=LITE_FLOW_ID),
                                            user_preferences_repository=_user_preferences_repository(_preferences()))
        # AND a user who gets that arm without taking part (not targeted, or the assignment failed)
        ab_testing_service.get_arm.return_value = Assignment.not_in_ab_test(COMPASS_EXPERIENCE_AB_TEST_KEY,
                                                                            LITE_FLOW_ID)

        # WHEN the flow of their new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the current flow
        assert actual_flow_id is None

    @pytest.mark.asyncio
    async def test_an_error_while_assigning_gives_the_current_flow(self, ab_testing_service: AsyncMock,
                                                                   given_conversation_flow_id: str | None):
        # GIVEN the A/B test is on, and assigning an arm fails
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id,
                                            ab_tests=_compass_experience(),
                                            user_preferences_repository=_user_preferences_repository(_preferences()))
        ab_testing_service.get_arm.side_effect = RuntimeError("given assignment failure")

        # WHEN the flow of a new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the current flow, and no error
        assert actual_flow_id is None

    @pytest.mark.asyncio
    async def test_a_failed_user_lookup_gives_the_current_flow(self, ab_testing_service: AsyncMock,
                                                               given_conversation_flow_id: str | None):
        # GIVEN the A/B test is on, and the user cannot be read
        given_repository = _user_preferences_repository(None)
        given_repository.get_user_preference_by_user_id.side_effect = RuntimeError("given database failure")
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id,
                                            ab_tests=_compass_experience(),
                                            user_preferences_repository=given_repository)

        # WHEN the flow of a new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the current flow, and no error
        assert actual_flow_id is None
        # AND no arm to be assigned
        ab_testing_service.get_arm.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_an_unknown_user_gets_the_current_flow_without_an_arm(self, ab_testing_service: AsyncMock,
                                                                        given_conversation_flow_id: str | None):
        # GIVEN the A/B test is on, and a request with no known user
        selector = ConversationFlowSelector(conversation_flow_id=given_conversation_flow_id,
                                            ab_tests=_compass_experience(),
                                            user_preferences_repository=_user_preferences_repository(None))

        # WHEN the flow of a new conversation is selected
        actual_flow_id = await selector.select_flow_id(GIVEN_SESSION_ID)

        # THEN expect the current flow
        assert actual_flow_id is None
        # AND no arm to be assigned, so nobody is counted in the A/B test
        ab_testing_service.get_arm.assert_not_awaited()


class TestValidateCompassExperienceArms:
    """Tests for refusing to start with an arm no conversation could run."""

    @pytest.mark.parametrize("given_ab_tests", [
        {},
        _another_ab_test(),
        _compass_experience(),
        _compass_experience(arms={CLASSIC_ARM: 0.5, LITE_FLOW_ID: 0.25, OTHER_FLOW_ID: 0.25}),
        _compass_experience(enabled=False, arms={CLASSIC_ARM: 0.5, "unknown_flow": 0.5}),
    ], ids=["no A/B tests", "only another A/B test", "standard config", "several flows", "disabled"])
    def test_accepts_the_current_flow_and_existing_flows(self, given_ab_tests: ABTestsConfig):
        # GIVEN A/B tests with nothing to route to an unknown flow
        # WHEN the arms are validated
        # THEN expect no error
        validate_compass_experience_arms(given_ab_tests, REGION_CONTEXT_ID)

    # the second one is the flow's id in the wrong case, the third the current flow's
    @pytest.mark.parametrize("given_arm", ["unknown_flow", "Compass_Lite", "classic"])
    def test_rejects_an_arm_that_is_not_a_flow(self, given_arm: str):
        # GIVEN an arm that is neither the current flow nor a conversation flow
        given_ab_tests = _compass_experience(arms={CLASSIC_ARM: 0.5, given_arm: 0.5})

        # WHEN the arms are validated
        with pytest.raises(FlowSpecError) as actual_error:
            validate_compass_experience_arms(given_ab_tests, REGION_CONTEXT_ID)

        # THEN expect the error to name the arm, the A/B test and the variable to fix
        for expected in (given_arm, COMPASS_EXPERIENCE_AB_TEST_KEY, "BACKEND_AB_TESTS"):
            assert expected in str(actual_error.value)

    def test_rejects_an_unknown_region_context(self):
        # GIVEN a region context that does not exist
        # WHEN the arms are validated with it
        # THEN expect an error, as no conversation flow could run
        with pytest.raises(FlowSpecError, match="unknown_region"):
            validate_compass_experience_arms(_compass_experience(), "unknown_region")
