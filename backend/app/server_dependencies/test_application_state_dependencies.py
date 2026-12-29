# pylint: disable=missing-function-docstring  # test names describe each test
"""
The flow of new conversations in the three modes, from the environment variables' values to the stored conversation,
with GrowthBook and a real database.
"""
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import parse_ab_tests_config
from app.ab_testing.lifecycle import start_ab_testing, stop_ab_testing
from app.app_config import ApplicationConfig, set_application_config
from app.application_state import ApplicationState, ApplicationStateManager
from app.context_vars import user_id_ctx_var
from app.conversation_flows.flow_selector import CLASSIC_ARM, COMPASS_EXPERIENCE_AB_TEST_KEY
from app.metrics.services.service import IMetricsService
from app.server_dependencies import application_state_dependencies
from app.server_dependencies.application_state_dependencies import get_application_state_manager
from app.store.database_application_state_store import DatabaseApplicationStateStore
from app.users.generate_session_id import generate_new_session_id
from app.users.repositories import UserPreferenceRepository
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from app.users.types import UserPreferences

LITE_FLOW_ID = "compass_lite"
OTHER_FLOW_ID = "compass_lite_breadth_first"

GIVEN_LAUNCH = datetime(2027, 1, 15, tzinfo=timezone.utc)

DeploymentStarter = Callable[..., Awaitable[ApplicationStateManager]]


def _ab_tests_env(*, arm_for_everyone: str = LITE_FLOW_ID, enabled: bool = True) -> str:
    """The standard value of BACKEND_AB_TESTS, except that one arm gets every participant, so a test knows theirs."""
    arms = {CLASSIC_ARM: 0.0, LITE_FLOW_ID: 0.0} | {arm_for_everyone: 1.0}
    return json.dumps({COMPASS_EXPERIENCE_AB_TEST_KEY: {
        "enabled": enabled,
        "unit": "user",
        "default_arm": CLASSIC_ARM,
        "arms": arms,
        "bucket_version": 0,
        "targeting": {"signed_up_after": GIVEN_LAUNCH.isoformat()},
    }})


@pytest_asyncio.fixture(name="application_db")
async def _application_db(
        in_memory_application_database: Awaitable[AsyncIOMotorDatabase[dict[str, Any]]]
) -> AsyncIOMotorDatabase[dict[str, Any]]:
    return await in_memory_application_database


@pytest_asyncio.fixture(name="start_deployment")
async def _start_deployment(application_db: AsyncIOMotorDatabase[dict[str, Any]],
                            setup_application_config: ApplicationConfig,
                            monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[DeploymentStarter]:
    """Starts the backend's state manager with the values of the two variables. Call it again to redeploy."""

    async def _start(*, ab_tests_env: str | None = None,
                     conversation_flow_id: str | None = None) -> ApplicationStateManager:
        await stop_ab_testing()
        ab_tests = parse_ab_tests_config(ab_tests_env)
        set_application_config(setup_application_config.model_copy(
            update={"ab_tests": ab_tests, "conversation_flow_id": conversation_flow_id}))
        await start_ab_testing(ab_tests, application_db, AsyncMock(spec=IMetricsService))
        monkeypatch.setattr(application_state_dependencies, "_application_state_manager_singleton", None)
        return await get_application_state_manager(application_db, UserPreferenceRepository(application_db))

    yield _start
    await stop_ab_testing()


async def _given_user(application_db: AsyncIOMotorDatabase[dict[str, Any]], signed_up_at: datetime) -> None:
    """A user who signed up at the given time, and makes the requests of the test."""
    given_user_id = "user-1"
    await UserPreferenceRepository(application_db).insert_user_preference(given_user_id, UserPreferences(
        language="en", accepted_tc=signed_up_at,
        sensitive_personal_data_requirement=SensitivePersonalDataRequirement.NOT_REQUIRED))
    user_id_ctx_var.set(given_user_id)


async def _flow_id_of(manager: ApplicationStateManager, session_id: int) -> str | None:
    """The flow the conversation runs. Creates the conversation if it has not started."""
    state = await manager.get_state(session_id)
    # both must agree: one routes the turns, the other holds the flow's progress
    assert (state.conversation_flow_state is not None) == (state.agent_director_state.conversation_flow_id is not None)
    return state.agent_director_state.conversation_flow_id


class TestFlowOfNewConversations:
    """Tests for which flow a conversation runs, by mode and user."""

    @pytest.mark.asyncio
    async def test_the_current_flow_with_neither_variable_set(self, application_db: AsyncIOMotorDatabase,
                                                              start_deployment: DeploymentStarter):
        # GIVEN a deployment with neither variable set
        manager = await start_deployment()
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH)

        # WHEN a user starts a conversation
        actual_flow_id = await _flow_id_of(manager, generate_new_session_id())

        # THEN expect it to run the current flow
        assert actual_flow_id is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_ab_tests_env", [None, _ab_tests_env(enabled=False)],
                             ids=["A/B test missing", "A/B test disabled"])
    async def test_the_configured_flow_with_the_ab_test_off(self, application_db: AsyncIOMotorDatabase,
                                                            start_deployment: DeploymentStarter,
                                                            given_ab_tests_env: str | None):
        # GIVEN a deployment on Compass lite for everyone, that does not run the A/B test
        manager = await start_deployment(ab_tests_env=given_ab_tests_env, conversation_flow_id=LITE_FLOW_ID)
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH)

        # WHEN a user starts a conversation
        actual_flow_id = await _flow_id_of(manager, generate_new_session_id())

        # THEN expect it to run Compass lite
        assert actual_flow_id == LITE_FLOW_ID

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_conversation_flow_id", [None, OTHER_FLOW_ID])
    @pytest.mark.parametrize("given_arm, expected_flow_id", [(CLASSIC_ARM, None), (LITE_FLOW_ID, LITE_FLOW_ID)])
    async def test_the_flow_of_the_arm_with_the_ab_test_on(self, application_db: AsyncIOMotorDatabase,
                                                           start_deployment: DeploymentStarter,
                                                           given_conversation_flow_id: str | None, given_arm: str,
                                                           expected_flow_id: str | None):
        # GIVEN a deployment that runs the A/B test, with or without a flow for everyone
        manager = await start_deployment(ab_tests_env=_ab_tests_env(arm_for_everyone=given_arm),
                                         conversation_flow_id=given_conversation_flow_id)
        # AND a user who signed up at the start date
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH)

        # WHEN the user starts two conversations
        actual_flow_ids = [await _flow_id_of(manager, generate_new_session_id()) for _ in range(2)]

        # THEN expect both to run the flow of the user's arm
        assert actual_flow_ids == [expected_flow_id, expected_flow_id]

    @pytest.mark.asyncio
    async def test_the_current_flow_for_a_user_who_signed_up_before_the_start_date(
            self, application_db: AsyncIOMotorDatabase, start_deployment: DeploymentStarter):
        # GIVEN the A/B test is on, with every participant on Compass lite
        manager = await start_deployment(ab_tests_env=_ab_tests_env(), conversation_flow_id=OTHER_FLOW_ID)
        # AND a user who signed up before the start date
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH - timedelta(seconds=1))

        # WHEN the user starts a conversation
        actual_flow_id = await _flow_id_of(manager, generate_new_session_id())

        # THEN expect it to run the current flow
        assert actual_flow_id is None

    @pytest.mark.asyncio
    async def test_a_started_conversation_keeps_its_flow_when_the_mode_changes(
            self, application_db: AsyncIOMotorDatabase, start_deployment: DeploymentStarter):
        # GIVEN a user who takes part in the A/B test whenever it is on
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH)
        # AND a conversation they started in each mode, in turn
        modes: list[tuple[dict[str, str], str | None]] = [
            ({}, None),
            ({"conversation_flow_id": OTHER_FLOW_ID}, OTHER_FLOW_ID),
            ({"ab_tests_env": _ab_tests_env()}, LITE_FLOW_ID),
        ]
        started: dict[int, str | None] = {}
        for given_variables, expected_flow_id in modes:
            manager = await start_deployment(**given_variables)
            session_id = generate_new_session_id()
            assert await _flow_id_of(manager, session_id) == expected_flow_id
            started[session_id] = expected_flow_id

        for given_variables, _ in modes:
            # WHEN the deployment changes to any of the modes
            manager = await start_deployment(**given_variables)

            # THEN expect every conversation to still run the flow it started on
            assert {session_id: await _flow_id_of(manager, session_id) for session_id in started} == started

    @pytest.mark.asyncio
    async def test_two_requests_that_create_a_conversation_on_different_flows_leave_it_on_one(
            self, application_db: AsyncIOMotorDatabase, start_deployment: DeploymentStarter):
        # GIVEN a deployment and a user on Compass lite
        manager = await start_deployment(ab_tests_env=_ab_tests_env())
        await _given_user(application_db, signed_up_at=GIVEN_LAUNCH)
        # AND a request that has created their conversation
        given_session_id = generate_new_session_id()
        assert await _flow_id_of(manager, given_session_id) == LITE_FLOW_ID

        # WHEN a request that started at the same time, and failed to get the arm, saves the current flow after it
        await DatabaseApplicationStateStore(application_db).save_state(
            ApplicationState.new_state(session_id=given_session_id))

        # THEN expect the conversation to still run Compass lite
        assert await _flow_id_of(manager, given_session_id) == LITE_FLOW_ID
