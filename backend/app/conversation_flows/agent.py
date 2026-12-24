"""
:class:`ConversationFlowAgent`: the conversation flow runner behind the backend's :class:`~app.agent.agent.Agent` interface.

This is the only adapter between the conversation flow orchestrator and the rest of the backend. The director routes a turn to
it exactly as it routes one to any other agent; the agent loads the session's pinned specs, runs one
turn through :class:`~app.conversation_flows.orchestrator.ConversationFlowOrchestrator`, and projects the result
into the explore-experiences state so the Skills Report and the experiences API see it.
"""
import time

from app.agent.agent import Agent
from app.agent.agent_types import AgentInput, AgentOutput, AgentType
from app.agent.explore_experiences_agent_director import ExploreExperiencesAgentDirectorState
from app.agent.skill_linker.linker import ISkillLinker
from app.conversation_flows.config.loader import FlowBundle, load_flow_bundle
from app.conversation_flows.orchestrator import ConversationFlowOrchestrator
from app.conversation_flows.projection import project_to_explore_state
from app.conversation_flows.stages.decision_gated_extractor import DecisionGatedExtractor
from app.conversation_flows.stages.decision_guardrails import DecisionGuardrails
from app.conversation_flows.stages.extractor import LLMExtractor
from app.conversation_flows.stages.interviewer import LLMInterviewer
from app.conversation_flows.stages.planner import YamlFlowPlanner
from app.conversation_flows.state import ConversationFlowState, PinnedSpecs
from app.conversation_memory.conversation_memory_manager import ConversationContext


class ConversationFlowAgent(Agent):
    """
    Runs a session of a declarative conversation flow.

    The agent is stateless between turns: :meth:`set_state` hands it the session's state before each
    turn, exactly as the other stateful agents of the backend are driven.
    """

    def __init__(self, *, skill_linker: ISkillLinker) -> None:
        """
        :param skill_linker: The linker this deployment is configured with, used by the ``link_skills`` milestone.
        """
        super().__init__(agent_type=AgentType.CONVERSATION_FLOW_AGENT)
        self._skill_linker = skill_linker
        self._state: ConversationFlowState | None = None
        self._explore_state: ExploreExperiencesAgentDirectorState | None = None

    def set_state(self,
                  flow_state: ConversationFlowState,
                  explore_state: ExploreExperiencesAgentDirectorState) -> None:
        """
        Set the state of the session this turn belongs to.

        :param flow_state: The conversation flow's own state, which the turn reads and writes.
        :param explore_state: The explore-experiences state the experiences are projected into.
        """
        self._state = flow_state
        self._explore_state = explore_state

    async def execute(self, user_input: AgentInput, context: ConversationContext) -> AgentOutput:
        if self._state is None or self._explore_state is None:
            raise ValueError("ConversationFlowAgent: execute() called before set_state()")

        started_at = time.time()
        if self._state.turn_tracking.last_assistant_message is None:
            # Nothing has been asked yet, so this turn is the flow's opener, whatever the person sent to start
            # the conversation (usually an empty message). The opener is the conversation's welcome.
            if not user_input.message.strip():
                # The director saves the input it passed in to the history, so mark that one, as the other
                # agents do: an empty message nobody typed would otherwise come back as an empty bubble.
                user_input.is_artificial = True
            user_input = AgentInput(message="", is_artificial=True, sent_at=user_input.sent_at)
        bundle = self._load_pinned_bundle(self._state.pinned)
        self._state.align_topic_coverage(bundle.flow.config)
        orchestrator = ConversationFlowOrchestrator(
            bundle=bundle,
            extractor=DecisionGatedExtractor(bundle, inner=LLMExtractor(bundle, logger=self.logger), logger=self.logger),
            interviewer=LLMInterviewer(bundle, logger=self.logger),
            planner=YamlFlowPlanner(bundle),
            skill_linker=self._skill_linker,
            country_of_user=self._explore_state.country_of_user,
            semantic_guardrails=DecisionGuardrails(bundle, logger=self.logger),
            logger=self.logger,
        )

        message, trace = await orchestrator.run_turn(state=self._state, user_input=user_input, context=context)

        # After every turn, not only at the end: the sidebar, GET /experiences and the metrics recorder
        # all read the projected experiences while the conversation is still running.
        project_to_explore_state(self._state, self._explore_state)

        return AgentOutput(
            message_for_user=message,
            finished=self._state.finished,
            agent_type=self.agent_type,
            agent_response_time_in_sec=round(time.time() - started_at, 2),
            llm_stats=trace.llm_calls,
        )

    @property
    def closing_message(self) -> str | None:
        """
        The message the flow closed the interview with, as the person is to read it, or None while it is open.

        It is the flow's ``closing``, composed by the orchestrator: word for word when it is ``fixed``, adapted to
        the conversation when it is ``adapted``. The farewell agent sends it.
        """
        if self._state is None or not self._state.finished:
            return None
        return self._state.turn_tracking.last_assistant_message

    def _load_pinned_bundle(self, pinned: PinnedSpecs) -> FlowBundle:
        """
        Load the specs the session was pinned to, and warn when they are no longer the ones it started with.

        v1 specs ship in the repository, so a deploy can change a spec under a running session. The
        session keeps going with the new spec rather than breaking: the state does not depend on the
        wording of a question, and refusing to serve a session over a reworded spec would be worse than
        the drift. The warning is what makes the drift visible when a transcript is read later.
        """
        bundle = load_flow_bundle(pinned.flow_id, pinned.region_context_id)
        current = PinnedSpecs.from_bundle(bundle)
        if current != pinned:
            self.logger.warning(
                "The specs of flow '%s' changed since this session started; it carries on with the new ones. "
                "Pinned: %s. Loaded: %s.",
                pinned.flow_id, pinned.model_dump(), current.model_dump(),
                extra={"pinned_specs": pinned.model_dump(), "loaded_specs": current.model_dump()},
            )
        return bundle
