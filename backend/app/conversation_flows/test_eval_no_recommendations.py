# pylint: disable=missing-function-docstring  # test names describe each test
"""
Deterministic evaluation of the ticket's two routing criteria, from the outside.

The first: a session pinned to a conversation flow never reaches preference elicitation, matching or
recommendations. The second: a session with no flow still does, exactly as it did before. Both are
asserted on spies that record every call, so "nothing was recommended" is a fact about calls made,
not an inference from the agent that happened to answer.

Every agent is a stub. What is under test is where a turn goes and what gets called on the way, which
is the director's decision, not any agent's.
"""
from unittest.mock import MagicMock

import pytest

from app.agent.agent import Agent
from app.agent.agent_director import llm_agent_director as director_module
from app.agent.agent_director.abstract_agent_director import AgentDirectorState, ConversationPhase
from app.agent.agent_director.llm_agent_director import LLMAgentDirector
from app.agent.agent_types import AgentInput, AgentOutput, AgentType
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.context_vars import user_language_ctx_var
from app.conversation_memory.conversation_memory_manager import ConversationMemoryManager
from app.conversation_memory.conversation_memory_types import ConversationMemoryManagerState
from app.i18n.types import Locale
from app.server_config import TO_BE_SUMMARIZED_WINDOW_SIZE, UNSUMMARIZED_WINDOW_SIZE
from app.user_recommendations.services.service import IUserRecommendationsService
from app.user_recommendations.types import UserRecommendations

SESSION_ID = 1
LITE_FLOW_ID = "compass_lite"
TURNS_TO_THE_END = 6
"""Enough turns for the counseling and the farewell to each have answered."""

AGENTS_A_FLOW_MAY_USE = {AgentType.CONVERSATION_FLOW_AGENT, AgentType.FAREWELL_AGENT}
"""The flow's own opener welcomes the person, so not even the welcome agent runs."""

STUBBED_AGENTS: dict[str, AgentType] = {
    "WelcomeAgent": AgentType.WELCOME_AGENT,
    "ExploreExperiencesAgentDirector": AgentType.EXPLORE_EXPERIENCES_AGENT,
    "PreferenceElicitationAgent": AgentType.PREFERENCE_ELICITATION_AGENT,
    "RecommenderAdvisorAgent": AgentType.RECOMMENDER_ADVISOR_AGENT,
    "FarewellAgent": AgentType.FAREWELL_AGENT,
    "ConversationFlowAgent": AgentType.CONVERSATION_FLOW_AGENT,
}
"""The agent classes the director builds, and the type each of them answers as."""


class _SpyRecommendationsService(IUserRecommendationsService):
    """A recommendations service that records every call instead of making one."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def upsert(self, user_id: str, data: UserRecommendations) -> None:
        self.calls.append("upsert")

    async def get_by_user_id(self, user_id: str) -> UserRecommendations | None:
        self.calls.append("get_by_user_id")
        return None

    async def has_recommendations(self, user_id: str) -> bool:
        self.calls.append("has_recommendations")
        return False


class _StubAgent(Agent):
    """An agent that answers at once and records that it was asked."""

    def __init__(self, agent_type: AgentType) -> None:
        super().__init__(agent_type=agent_type)
        self.calls = 0
        self.closing_message: str | None = None
        """As a harness: the message it closed with. The director hands it to the farewell."""

    def set_closing_message(self, closing_message: str | None) -> None:
        """As a farewell: the director hands it the flow's closing message."""

    async def execute(self, user_input: AgentInput, context) -> AgentOutput:
        self.calls += 1
        return AgentOutput(message_for_user=f"{self.agent_type.name} says something",
                           finished=True,
                           agent_type=self.agent_type,
                           agent_response_time_in_sec=0,
                           llm_stats=[])


@pytest.fixture(autouse=True)
def _given_a_conversation_language():
    """The director's own messages are localized, which reads the locale of the turn from the context."""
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


@pytest.fixture(name="given_matching_service")
def _given_matching_service(monkeypatch) -> MagicMock:
    """The matching service the director resolves, replaced by a spy that records every call."""
    matching_service = MagicMock()
    matching_service.algorithm_version = "spy"
    monkeypatch.setattr(director_module, "get_matching_service", lambda: matching_service)
    return matching_service


def _a_director(state: AgentDirectorState,
                recommendations: IUserRecommendationsService) -> LLMAgentDirector:
    conversation_manager = ConversationMemoryManager(UNSUMMARIZED_WINDOW_SIZE, TO_BE_SUMMARIZED_WINDOW_SIZE)
    conversation_manager.set_state(ConversationMemoryManagerState(session_id=state.session_id))
    director = LLMAgentDirector(conversation_manager=conversation_manager,
                                search_services=MagicMock(),
                                experience_pipeline_config=ExperiencePipelineConfig(),
                                user_recommendations_service=recommendations)
    director.set_state(state)
    return director


async def _run_a_whole_conversation(director: LLMAgentDirector) -> None:
    for _ in range(TURNS_TO_THE_END):
        if director._state.current_phase == ConversationPhase.ENDED:  # pylint: disable=protected-access
            return
        await director.execute(AgentInput(message="Hello"))


class TestASessionPinnedToAFlowIsNeverRecommendedAnything:
    """Tests the ticket's criterion that the lite flow stops at the Skills Report."""

    @pytest.mark.asyncio
    async def test_only_the_flow_and_the_farewell_ever_run(self, given_agents, given_matching_service):  # pylint: disable=unused-argument
        # GIVEN a session pinned to the lite flow
        given_state = AgentDirectorState(session_id=SESSION_ID, conversation_flow_id=LITE_FLOW_ID)
        given_recommendations = _SpyRecommendationsService()

        # WHEN the whole conversation is played out
        await _run_a_whole_conversation(_a_director(given_state, given_recommendations))

        # THEN expect the conversation to have ended
        assert given_state.current_phase == ConversationPhase.ENDED

        # AND expect only the two agents a flow may use to have run
        actual_agents_that_ran = {agent_type for agent_type, agent in given_agents.items() if agent.calls}
        assert actual_agents_that_ran == AGENTS_A_FLOW_MAY_USE

        # AND expect nothing to have been asked of the recommendations or the matching service
        assert not given_recommendations.calls
        assert not given_matching_service.method_calls

    @pytest.mark.asyncio
    async def test_the_flow_runs_the_whole_counseling_phase_on_its_own(self, given_agents, given_matching_service):  # pylint: disable=unused-argument
        # GIVEN a session pinned to the lite flow that is being counseled
        given_state = AgentDirectorState(session_id=SESSION_ID,
                                         conversation_flow_id=LITE_FLOW_ID,
                                         current_phase=ConversationPhase.COUNSELING)
        given_director = _a_director(given_state, _SpyRecommendationsService())

        # WHEN the director picks the agent for the turn
        actual_agent_type = await given_director.get_suitable_agent_type(
            user_input=AgentInput(message="I washed cars at a garage"),
            phase=ConversationPhase.COUNSELING,
            context=MagicMock())

        # THEN expect the harness, not the agent that would lead to recommendations
        assert actual_agent_type == AgentType.CONVERSATION_FLOW_AGENT


class TestALegacySessionStillGetsItsRecommendations:
    """The other half of the criterion: with no flow configured, nothing about today's journey changes."""

    @pytest.mark.asyncio
    async def test_a_session_with_no_flow_still_reaches_preference_elicitation(self, given_agents, given_matching_service):  # pylint: disable=unused-argument
        # GIVEN a session with no conversation flow
        given_state = AgentDirectorState(session_id=SESSION_ID)

        # WHEN the whole conversation is played out
        await _run_a_whole_conversation(_a_director(given_state, _SpyRecommendationsService()))

        # THEN expect the journey to have gone through experiences and then preferences, as it always has
        assert given_agents[AgentType.EXPLORE_EXPERIENCES_AGENT].calls > 0
        assert given_agents[AgentType.PREFERENCE_ELICITATION_AGENT].calls > 0

        # AND expect the harness never to have been asked for anything
        assert given_agents[AgentType.CONVERSATION_FLOW_AGENT].calls == 0
