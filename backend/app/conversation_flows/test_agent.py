# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the adapter between the harness and the backend's Agent interface.

The Extractor and the Interviewer are patched with doubles, so the agent runs a real turn through the
real orchestrator without a model call.
"""
import logging

import pytest

from app.agent.agent_types import AgentInput, AgentType
from app.agent.explore_experiences_agent_director import DiveInPhase, ExploreExperiencesAgentDirectorState
from app.conversation_flows import agent as flow_agent_module
from app.conversation_flows._test_agent_doubles import (
    FakeSkillLinker,
    InterviewerLLMFactory,
    ScriptedExtractor,
    a_conversation_context,
)
from app.conversation_flows.config.loader import clear_spec_cache, load_flow_bundle
from app.conversation_flows.agent import ConversationFlowAgent
from app.conversation_flows.stages._test_fixtures import LITE_FLOW_ID, REGION_CONTEXT_ID, WAGED, added, fake_extraction
from app.conversation_flows.stages.interviewer import LLMInterviewer
from app.conversation_flows.state import ConversationFlowState
from app.countries import Country

SESSION_ID = 1
WASHING_CARS = "Washing cars at a garage"


@pytest.fixture(name="given_offline_stages")
def _given_offline_stages(monkeypatch) -> ScriptedExtractor:
    """Make the agent's two LLM stages answer from doubles instead of a model."""
    extractor = ScriptedExtractor()
    monkeypatch.setattr(flow_agent_module, "LLMExtractor", lambda bundle, logger=None: extractor)
    monkeypatch.setattr(flow_agent_module, "DecisionGatedExtractor", lambda bundle, inner, logger=None: inner)
    monkeypatch.setattr(flow_agent_module, "DecisionGuardrails", lambda bundle, logger=None: None)
    monkeypatch.setattr(flow_agent_module, "LLMInterviewer",
                        lambda bundle, logger=None: LLMInterviewer(bundle, llm_factory=InterviewerLLMFactory()))
    return extractor


def _given_agent() -> tuple[ConversationFlowAgent, ConversationFlowState, ExploreExperiencesAgentDirectorState]:
    clear_spec_cache()
    bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)
    flow_state = ConversationFlowState.new(SESSION_ID, bundle)
    explore_state = ExploreExperiencesAgentDirectorState(session_id=SESSION_ID, country_of_user=Country.KENYA)
    agent = ConversationFlowAgent(skill_linker=FakeSkillLinker())
    agent.set_state(flow_state, explore_state)
    return agent, flow_state, explore_state


class TestExecute:
    """Tests for one turn run through the agent."""

    @pytest.mark.asyncio
    async def test_the_opening_turn_asks_the_flows_first_question(self, given_offline_stages):  # pylint: disable=unused-argument
        # GIVEN an agent on a session that has not started
        given_agent, given_flow_state, _ = _given_agent()

        # WHEN the director wakes it up
        actual_output = await given_agent.execute(AgentInput(message="", is_artificial=True),
                                                  a_conversation_context([]))

        # THEN expect a message from the harness, with the interview still open
        assert actual_output.message_for_user
        assert actual_output.finished is False
        assert actual_output.agent_type == AgentType.CONVERSATION_FLOW_AGENT
        assert given_flow_state.turn_tracking.last_assistant_message == actual_output.message_for_user

    @pytest.mark.asyncio
    async def test_an_experience_the_person_reports_is_projected_for_the_rest_of_the_backend(
            self, given_offline_stages: ScriptedExtractor):
        # GIVEN an agent on a session that has opened
        given_agent, _, given_explore_state = _given_agent()
        given_offline_stages.next_result = fake_extraction()
        await given_agent.execute(AgentInput(message="", is_artificial=True), a_conversation_context([]))

        # WHEN the person reports an experience
        given_offline_stages.next_result = fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats"))
        await given_agent.execute(AgentInput(message="I washed cars at a garage"), a_conversation_context([]))

        # THEN expect it to be in the state the Skills Report and the experiences API read
        assert [experience.experience_title
                for experience in given_explore_state.explored_experiences] == [WASHING_CARS]
        actual_uuid = given_explore_state.explored_experiences[0].uuid
        assert given_explore_state.experiences_state[actual_uuid].dive_in_phase == DiveInPhase.PROCESSED

    @pytest.mark.asyncio
    async def test_the_first_turn_is_the_opener_whatever_the_person_sent(self, given_offline_stages):
        # GIVEN an agent on a session that has not started
        given_agent, given_flow_state, _ = _given_agent()

        # WHEN the conversation starts with a message from the person, as it does without a welcome agent
        actual_output = await given_agent.execute(AgentInput(message="Hello"), a_conversation_context([]))

        # THEN expect the flow's opener, with nothing extracted from the message
        assert not given_offline_stages.user_messages
        assert actual_output.message_for_user
        assert given_flow_state.turn_tracking.phase == "opener"

    @pytest.mark.asyncio
    async def test_an_empty_message_that_starts_the_conversation_is_marked_artificial(
            self, given_offline_stages):  # pylint: disable=unused-argument
        # GIVEN an agent on a session that has not started
        given_agent, _, _ = _given_agent()

        # AND the empty message the client sends to start a conversation
        given_input = AgentInput(message="")

        # WHEN the director runs the opening turn with it
        await given_agent.execute(given_input, a_conversation_context([]))

        # THEN expect the input the director saves to the history to be marked artificial,
        # so it is not shown to the person as an empty message
        assert given_input.is_artificial is True

    @pytest.mark.asyncio
    async def test_a_message_the_person_typed_to_start_the_conversation_is_not_marked_artificial(
            self, given_offline_stages):  # pylint: disable=unused-argument
        # GIVEN an agent on a session that has not started
        given_agent, _, _ = _given_agent()

        # AND a message the person typed to start the conversation
        given_input = AgentInput(message="Hello")

        # WHEN the director runs the opening turn with it
        await given_agent.execute(given_input, a_conversation_context([]))

        # THEN expect it to stay a message of the person's, shown in the history
        assert given_input.is_artificial is False

    @pytest.mark.asyncio
    async def test_the_closing_message_is_what_the_flow_closed_with(self, given_offline_stages):
        # GIVEN an agent on a session that has opened
        given_agent, given_flow_state, _ = _given_agent()
        given_offline_stages.next_result = fake_extraction()
        await given_agent.execute(AgentInput(message="", is_artificial=True), a_conversation_context([]))

        # AND the interview is still open
        assert given_agent.closing_message is None

        # WHEN the person asks to stop
        given_offline_stages.next_result = fake_extraction(intent="USER_REQUESTED_STOP")
        actual_output = await given_agent.execute(AgentInput(message="I want to stop"), a_conversation_context([]))

        # THEN expect the closing message to be the message the interview closed with
        assert actual_output.finished is True
        assert given_flow_state.finished is True
        assert given_agent.closing_message == actual_output.message_for_user

    @pytest.mark.asyncio
    async def test_a_turn_before_the_state_is_set_is_refused(self):
        # GIVEN an agent that has not been given a session
        given_agent = ConversationFlowAgent(skill_linker=FakeSkillLinker())

        # WHEN a turn is run
        # THEN expect it to be refused, rather than running against no session
        with pytest.raises(ValueError, match="set_state"):
            await given_agent.execute(AgentInput(message="Hello"), a_conversation_context([]))


class TestPinnedSpecs:
    """Tests for a session whose specs changed under it, which a deploy can do (spec section 2.3)."""

    @pytest.mark.asyncio
    async def test_a_spec_that_changed_since_the_session_started_is_warned_about_and_carried_on_with(
            self, given_offline_stages, caplog):  # pylint: disable=unused-argument
        # GIVEN a session that started on an older version of its flow
        given_agent, given_flow_state, _ = _given_agent()
        given_flow_state.pinned.flow_hash = "a hash from before the spec was reworded"

        # WHEN a turn is run
        with caplog.at_level(logging.WARNING):
            actual_output = await given_agent.execute(AgentInput(message="", is_artificial=True),
                                                      a_conversation_context([]))

        # THEN expect the turn to have run, and the drift to have been reported
        assert actual_output.message_for_user
        assert any("changed since this session started" in record.message for record in caplog.records)

    @pytest.mark.asyncio
    async def test_a_session_on_the_current_specs_is_not_warned_about(self, given_offline_stages, caplog):  # pylint: disable=unused-argument
        # GIVEN a session on the specs that are deployed
        given_agent, _, _ = _given_agent()

        # WHEN a turn is run
        with caplog.at_level(logging.WARNING):
            await given_agent.execute(AgentInput(message="", is_artificial=True), a_conversation_context([]))

        # THEN expect nothing to be said about the specs
        assert not any("changed since this session started" in record.message for record in caplog.records)
