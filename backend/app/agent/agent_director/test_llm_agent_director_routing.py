# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for how the LLM agent director routes a conversation, with every agent stubbed.

What is under test is the director's own decisions: which agent a turn goes to and which phase the
conversation moves into. The agents themselves are doubles, so a routing change shows up here and
nowhere else, and no model or service is called.
"""
from unittest.mock import MagicMock

import pytest

from app.agent.agent import Agent
from app.agent.agent_director import llm_agent_director as director_module
from app.agent.agent_director.abstract_agent_director import (
    AgentDirectorState,
    ConversationPhase,
    CounselingSubPhase,
)
from app.agent.agent_director.llm_agent_director import LLMAgentDirector
from app.agent.agent_types import AgentInput, AgentOutput, AgentType
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.context_vars import user_language_ctx_var
from app.conversation_memory.conversation_memory_manager import ConversationMemoryManager
from app.conversation_memory.conversation_memory_types import ConversationMemoryManagerState
from app.i18n.types import Locale
from app.server_config import TO_BE_SUMMARIZED_WINDOW_SIZE, UNSUMMARIZED_WINDOW_SIZE

SESSION_ID = 1
A_FLOW_ID = "compass_lite"

STUBBED_AGENTS: dict[str, AgentType] = {
    "WelcomeAgent": AgentType.WELCOME_AGENT,
    "ExploreExperiencesAgentDirector": AgentType.EXPLORE_EXPERIENCES_AGENT,
    "PreferenceElicitationAgent": AgentType.PREFERENCE_ELICITATION_AGENT,
    "RecommenderAdvisorAgent": AgentType.RECOMMENDER_ADVISOR_AGENT,
    "FarewellAgent": AgentType.FAREWELL_AGENT,
    "ConversationFlowAgent": AgentType.CONVERSATION_FLOW_AGENT,
}
"""The agent classes the director builds, and the type each of them answers as."""


class _StubAgent(Agent):
    """An agent that answers at once and records that it was asked."""

    def __init__(self, agent_type: AgentType, *, finishes_after: int = 1) -> None:
        super().__init__(agent_type=agent_type)
        self.calls = 0
        self.finishes_after = finishes_after
        self.closing_message: str | None = None
        """As a harness: the message it finished with."""
        self.given_closing_message: str | None = None
        """As a farewell: the closing message the director handed it."""

    def set_closing_message(self, closing_message: str | None) -> None:
        self.given_closing_message = closing_message

    async def execute(self, user_input: AgentInput, context) -> AgentOutput:
        self.calls += 1
        message = f"{self.agent_type.name}, turn {self.calls}"
        finished = self.calls >= self.finishes_after
        if finished:
            self.closing_message = message
        return AgentOutput(message_for_user=message,
                           finished=finished,
                           agent_type=self.agent_type,
                           agent_response_time_in_sec=0,
                           llm_stats=[])


@pytest.fixture(autouse=True)
def _given_a_conversation_language():
    """The director's messages are localized, which reads the locale of the turn from the context."""
    token = user_language_ctx_var.set(Locale.EN_US)
    yield
    user_language_ctx_var.reset(token)


@pytest.fixture(name="given_agents")
def _given_agents(monkeypatch, setup_application_config) -> dict[AgentType, _StubAgent]:  # pylint: disable=unused-argument
    """Every agent the director builds, replaced by a stub that answers at once."""
    agents = {agent_type: _StubAgent(agent_type) for agent_type in STUBBED_AGENTS.values()}
    for class_name, agent_type in STUBBED_AGENTS.items():
        monkeypatch.setattr(director_module, class_name,
                            lambda *args, _agent_type=agent_type, **kwargs: agents[_agent_type])
    monkeypatch.setattr(director_module, "PipelineSkillLinker", lambda *args, **kwargs: MagicMock())
    return agents


async def _history_messages(director: LLMAgentDirector) -> list[str]:
    context = await director._conversation_manager.get_conversation_context()  # pylint: disable=protected-access
    return [turn.output.message_for_user for turn in context.all_history.turns]


def _given_director(state: AgentDirectorState) -> LLMAgentDirector:
    conversation_manager = ConversationMemoryManager(UNSUMMARIZED_WINDOW_SIZE, TO_BE_SUMMARIZED_WINDOW_SIZE)
    conversation_manager.set_state(ConversationMemoryManagerState(session_id=state.session_id))
    director = LLMAgentDirector(conversation_manager=conversation_manager,
                                search_services=MagicMock(),
                                experience_pipeline_config=ExperiencePipelineConfig(),
                                user_recommendations_service=MagicMock())
    director.set_state(state)
    return director


class TestRoutingASessionWithAConversationFlow:
    """Tests for a session pinned to a conversation flow, which runs the harness and stops there."""

    @pytest.mark.asyncio
    async def test_the_conversation_goes_from_the_flow_agent_to_the_farewell_without_the_welcome(self, given_agents):
        # GIVEN a session pinned to a conversation flow, at the start of the conversation
        given_state = AgentDirectorState(session_id=SESSION_ID, conversation_flow_id=A_FLOW_ID)
        given_director = _given_director(given_state)
        # AND a flow that closes on its third turn
        given_agents[AgentType.CONVERSATION_FLOW_AGENT].finishes_after = 3

        # WHEN the person sends a first message, and keeps answering until the conversation ends
        for _ in range(3):
            await given_director.execute(AgentInput(message="Hello"))

        # THEN expect the conversation to have ended
        assert given_state.current_phase == ConversationPhase.ENDED

        # AND expect the harness and the farewell to have run, and nothing else: the flow's opener is the welcome
        assert given_agents[AgentType.WELCOME_AGENT].calls == 0
        assert given_agents[AgentType.CONVERSATION_FLOW_AGENT].calls == 3
        assert given_agents[AgentType.FAREWELL_AGENT].calls == 1
        assert given_agents[AgentType.EXPLORE_EXPERIENCES_AGENT].calls == 0
        assert given_agents[AgentType.PREFERENCE_ELICITATION_AGENT].calls == 0
        assert given_agents[AgentType.RECOMMENDER_ADVISOR_AGENT].calls == 0

    @pytest.mark.asyncio
    async def test_the_first_message_of_the_conversation_is_the_flows_opener(self, given_agents):
        # GIVEN a session pinned to a conversation flow, at the start of the conversation
        given_state = AgentDirectorState(session_id=SESSION_ID, conversation_flow_id=A_FLOW_ID)
        given_director = _given_director(given_state)
        # AND a flow that does not close on its opener
        given_agents[AgentType.CONVERSATION_FLOW_AGENT].finishes_after = 2

        # WHEN the conversation starts
        await given_director.execute(AgentInput(message=""))

        # THEN expect the harness to have opened it, once, and the welcome agent not to have run
        assert given_agents[AgentType.CONVERSATION_FLOW_AGENT].calls == 1
        assert given_agents[AgentType.WELCOME_AGENT].calls == 0

        # AND expect the opener to be what the person reads
        assert await _history_messages(given_director) == ["CONVERSATION_FLOW_AGENT, turn 1"]

        # AND expect the conversation to be under way
        assert given_state.current_phase == ConversationPhase.COUNSELING

    @pytest.mark.asyncio
    async def test_the_counseling_phase_is_routed_to_the_flow_agent(self, given_agents):  # pylint: disable=unused-argument
        # GIVEN a session pinned to a conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID,
                                         conversation_flow_id=A_FLOW_ID,
                                         current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the director picks the agent for the turn
        actual_agent_type = await given_director.get_suitable_agent_type(
            user_input=AgentInput(message="I washed cars"),
            phase=ConversationPhase.COUNSELING,
            context=MagicMock())

        # THEN expect the harness
        assert actual_agent_type == AgentType.CONVERSATION_FLOW_AGENT

    @pytest.mark.asyncio
    async def test_a_finished_flow_agent_goes_straight_to_checkout(self, given_agents):  # pylint: disable=unused-argument
        # GIVEN a session pinned to a conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID,
                                         conversation_flow_id=A_FLOW_ID,
                                         current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the harness reports that the interview is over
        actual_phase = given_director._get_new_phase(  # pylint: disable=protected-access
            AgentOutput(message_for_user="Thank you for sharing all of that with me.",
                        finished=True,
                        agent_type=AgentType.CONVERSATION_FLOW_AGENT,
                        agent_response_time_in_sec=0,
                        llm_stats=[]))

        # THEN expect the conversation to go to checkout, skipping preference elicitation entirely
        assert actual_phase == ConversationPhase.CHECKOUT
        assert given_state.counseling_sub_phase == CounselingSubPhase.EXPLORE_EXPERIENCES

    @pytest.mark.asyncio
    async def test_the_farewell_sends_the_closing_message_of_the_flow(self, given_agents):
        # GIVEN a session pinned to a conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID,
                                         conversation_flow_id=A_FLOW_ID,
                                         current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the harness closes the interview
        await given_director.execute(AgentInput(message="No, that is all"))

        # THEN expect the farewell to have been handed the closing message the harness composed
        assert given_agents[AgentType.FAREWELL_AGENT].given_closing_message == "CONVERSATION_FLOW_AGENT, turn 1"

        # AND expect the person to read the farewell's message once, not the harness's copy of it as well
        assert await _history_messages(given_director) == ["FAREWELL_AGENT, turn 1"]

        # AND expect the conversation to have ended
        assert given_state.current_phase == ConversationPhase.ENDED

    @pytest.mark.asyncio
    async def test_the_farewell_sends_the_closing_message_even_with_inline_phase_transitions(
            self, given_agents, monkeypatch):
        # GIVEN a deployment that does not run the next agent on a phase transition
        monkeypatch.setattr(director_module.get_application_config(), "inline_phase_transition", True)
        # AND a session pinned to a conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID,
                                         conversation_flow_id=A_FLOW_ID,
                                         current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the harness closes the interview
        await given_director.execute(AgentInput(message="No, that is all"))

        # THEN expect the closing message to be sent in the same turn, since the harness's copy is not kept
        assert given_agents[AgentType.FAREWELL_AGENT].calls == 1
        assert await _history_messages(given_director) == ["FAREWELL_AGENT, turn 1"]


class TestRoutingALegacySession:
    """Tests for a session with no conversation flow, which must run exactly as it did before."""

    @pytest.mark.asyncio
    async def test_the_counseling_phase_is_routed_to_the_explore_experiences_agent(self, given_agents):  # pylint: disable=unused-argument
        # GIVEN a session with no conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID, current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the director picks the agent for the turn
        actual_agent_type = await given_director.get_suitable_agent_type(
            user_input=AgentInput(message="I washed cars"),
            phase=ConversationPhase.COUNSELING,
            context=MagicMock())

        # THEN expect the agent that has always handled it
        assert actual_agent_type == AgentType.EXPLORE_EXPERIENCES_AGENT

    @pytest.mark.asyncio
    async def test_a_finished_explore_experiences_agent_still_goes_to_preference_elicitation(self, given_agents):  # pylint: disable=unused-argument
        # GIVEN a session with no conversation flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID, current_phase=ConversationPhase.COUNSELING)
        given_director = _given_director(given_state)

        # WHEN the explore experiences agent reports that it is done
        actual_phase = given_director._get_new_phase(  # pylint: disable=protected-access
            AgentOutput(message_for_user="Let us talk about what you are looking for.",
                        finished=True,
                        agent_type=AgentType.EXPLORE_EXPERIENCES_AGENT,
                        agent_response_time_in_sec=0,
                        llm_stats=[]))

        # THEN expect the conversation to stay in counseling, moving on to preferences
        assert actual_phase == ConversationPhase.COUNSELING
        assert given_state.counseling_sub_phase == CounselingSubPhase.PREFERENCE_ELICITATION

    @pytest.mark.asyncio
    async def test_the_farewell_is_not_handed_a_closing_message(self, given_agents):
        # GIVEN a session with no conversation flow at checkout
        given_state = AgentDirectorState(session_id=SESSION_ID, current_phase=ConversationPhase.CHECKOUT)
        given_director = _given_director(given_state)
        given_agents[AgentType.FAREWELL_AGENT].given_closing_message = "left over from another session"

        # WHEN the farewell runs
        await given_director.execute(AgentInput(message="Bye"))

        # THEN expect it to compose its own farewell, as it always has
        assert given_agents[AgentType.FAREWELL_AGENT].calls == 1
        assert given_agents[AgentType.FAREWELL_AGENT].given_closing_message is None
