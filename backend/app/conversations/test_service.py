# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for how a conversation turn is saved."""
from typing import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.agent_director.abstract_agent_director import ConversationPhase
from app.agent.agent_types import AgentInput, AgentOutput, AgentType
from app.application_state import ApplicationState, ApplicationStateManager
from app.conversation_flows.state import (
    MAX_LINKING_ATTEMPTS,
    ConversationFlowExperience,
    ConversationFlowState,
)
from app.conversation_memory.conversation_memory_types import ConversationContext, ConversationHistory, ConversationTurn
from app.conversations.service import ConcurrentTurnError, ConversationService
from app.metrics.application_state_metrics_recorder.recorder import ApplicationStateMetricsRecorder
from app.store.in_memory_application_state_store import InMemoryApplicationStateStore

GIVEN_SESSION_ID = 1
GIVEN_USER_ID = "given-user"


async def _a_store_with_a_flow_session(
        *experiences: ConversationFlowExperience,
) -> InMemoryApplicationStateStore:
    store = InMemoryApplicationStateStore()
    state = ApplicationState.new_state(session_id=GIVEN_SESSION_ID, conversation_flow_id="compass_lite")
    state.agent_director_state.current_phase = ConversationPhase.COUNSELING
    state.conversation_flow_state.experiences.extend(experiences)
    await store.save_state(state)
    return store


def _a_service(store: InMemoryApplicationStateStore, *,
               summary: str,
               metrics_service: AsyncMock,
               during_turn: Callable[[], Awaitable[object]] | None = None,
               mutate_flow_state: Callable[[ConversationFlowState], None] | None = None) -> ConversationService:
    """A service whose turn uses one question and leaves ``summary`` as the summary of the conversation."""
    recorder = ApplicationStateMetricsRecorder(application_state_manager=ApplicationStateManager(store=store),
                                               metrics_service=metrics_service)
    memory_manager = MagicMock()
    memory_manager.get_conversation_context = AsyncMock(return_value=ConversationContext(
        all_history=ConversationHistory(turns=[ConversationTurn(
            index=0,
            input=AgentInput(message="Hi"),
            output=AgentOutput(message_for_user="Hello", finished=False, agent_type=AgentType.WELCOME_AGENT,
                               agent_response_time_in_sec=0.1, llm_stats=[]))])))
    agent_director = MagicMock()

    async def execute(**_kwargs):
        if during_turn is not None:
            await during_turn()
        flow_state = agent_director.get_conversation_flow_agent().set_state.call_args.args[0]
        flow_state.turn_tracking.questions_used += 1
        if mutate_flow_state is not None:
            mutate_flow_state(flow_state)
        memory_manager.set_state.call_args.args[0].summary = summary

    agent_director.execute = execute
    return ConversationService(application_state_metrics_recorder=recorder,
                               agent_director=agent_director,
                               conversation_memory_manager=memory_manager,
                               reaction_repository=AsyncMock(),
                               job_preferences_service=AsyncMock(),
                               user_recommendations_service=AsyncMock())


async def _send(service: ConversationService):
    return await service.send(GIVEN_USER_ID, GIVEN_SESSION_ID, "Hi", clear_memory=False, filter_pii=False)


@pytest.mark.asyncio
class TestSavingATurn:
    """A turn saves its flow state first, and nothing else when that fails."""

    async def test_consecutive_turns_are_saved(self, setup_application_config):  # pylint: disable=unused-argument
        # GIVEN a session that runs a conversation flow
        given_store = await _a_store_with_a_flow_session()

        # WHEN two turns run one after the other
        await _send(_a_service(given_store, summary="first", metrics_service=AsyncMock()))
        await _send(_a_service(given_store, summary="second", metrics_service=AsyncMock()))

        # THEN expect both to be saved
        actual_state = await given_store.get_state(GIVEN_SESSION_ID)
        assert actual_state.conversation_flow_state.turn_tracking.questions_used == 2
        assert actual_state.conversation_memory_manager_state.summary == "second"

    async def test_a_turn_overtaken_by_another_saves_nothing(
            self, setup_application_config):  # pylint: disable=unused-argument
        # GIVEN a turn during which another turn of the same session runs and is saved
        given_store = await _a_store_with_a_flow_session()
        given_other = _a_service(given_store, summary="other turn", metrics_service=AsyncMock())
        given_metrics_service = AsyncMock()
        given_service = _a_service(given_store, summary="overtaken turn", metrics_service=given_metrics_service,
                                   during_turn=lambda: _send(given_other))

        # WHEN the turn runs
        # THEN expect it to be rejected
        with pytest.raises(ConcurrentTurnError):
            await _send(given_service)

        # AND expect only the other turn to be saved, in the flow state and in the rest of the state
        actual_state = await given_store.get_state(GIVEN_SESSION_ID)
        assert actual_state.conversation_flow_state.turn_tracking.questions_used == 1
        assert actual_state.conversation_memory_manager_state.summary == "other turn"
        # AND expect no metrics for the rejected turn
        assert not given_metrics_service.mock_calls

    async def test_nothing_is_saved_when_saving_the_flow_state_fails(
            self, setup_application_config, mocker):  # pylint: disable=unused-argument
        # GIVEN a store that fails to update the flow state
        given_store = await _a_store_with_a_flow_session()
        mocker.patch.object(given_store, "update_state", side_effect=RuntimeError("database down"))
        given_metrics_service = AsyncMock()

        # WHEN a turn runs
        # THEN expect the error to reach the caller
        with pytest.raises(RuntimeError, match="database down"):
            await _send(_a_service(given_store, summary="failed turn", metrics_service=given_metrics_service))

        # AND expect the rest of the turn not to be saved or counted
        actual_state = await given_store.get_state(GIVEN_SESSION_ID)
        assert actual_state.conversation_memory_manager_state.summary != "failed turn"
        assert not given_metrics_service.mock_calls

    async def test_editing_an_exhausted_experience_returns_it_as_pending_on_that_turn(
            self, setup_application_config):  # pylint: disable=unused-argument
        # GIVEN a session with a PENDING experience that has exhausted its automatic linking attempts
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="WAGED",
            responsibilities=["Cleaned seats"],
            skill_linking_status="PENDING",
            linking_attempts=MAX_LINKING_ATTEMPTS,
        )
        given_store = await _a_store_with_a_flow_session(given_exp)

        # WHEN a turn updates the experience's responsibilities
        def _add_responsibility(flow_state: ConversationFlowState) -> None:
            flow_state.experiences[0].responsibilities.append("Vacuumed floors")

        actual_response = await _send(
            _a_service(given_store, summary="updated exp", metrics_service=AsyncMock(),
                       mutate_flow_state=_add_responsibility)
        )

        # THEN expect the turn response to report the experience as pending again, not failed
        assert actual_response.experiences_pending_skills == [given_exp.experience_id]
        assert actual_response.experiences_failed_skills == []
