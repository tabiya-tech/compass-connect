"""
Driving a whole harness conversation against real models, and keeping everything needed to score it.

The harness logs one structured line per turn (``ConversationFlowOrchestrator._log_turn``), and that line
carries the turn's whole :class:`TurnTrace`. The collector below reads the traces from there
rather than from a hook in the harness, so the evaluations stay outside the code they are evaluating:
nothing in ``app/conversation_flows`` knows that an evaluation exists.
"""
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from app.agent.agent_types import AgentInput, AgentOutput
from app.agent.experience import ExperienceEntity
from app.agent.skill_linker.linker import ISkillLinker
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig, PipelineSkillLinker
from app.application_state import ApplicationState
from app.conversation_flows.projection import sync_linked_skills_to_explore_state
from app.conversation_flows.skills import link_pending_experiences
from app.conversation_flows.state import ConversationFlowState, TurnTrace
from app.i18n.translation_service import get_i18n_manager
from app.store.in_memory_application_state_store import InMemoryApplicationStateStore
from app.vector_search.vector_search_dependencies import SearchServices
from evaluation_tests.conversation_flows.personas import Persona
from evaluation_tests.conversation_libs import conversation_generator
from evaluation_tests.conversation_libs.conversation_test_function import LLMSimulatedUser
from evaluation_tests.conversation_libs.evaluators.evaluation_result import ConversationRecord
from evaluation_tests.e2e_chat_executor import E2EChatExecutor

logger = logging.getLogger(__name__)

TURN_TRACE_LOG_FIELD = "turn_trace"
"""The ``extra`` field the orchestrator logs each turn's trace under."""

SESSION_ID_LOG_FIELD = "trace_session_id"
"""The ``extra`` field the orchestrator logs the trace's session under. Not ``session_id``: the app's
``SessionIdLogFilter`` overwrites that one with the request's context variable on any record it sees."""


class TurnTraceCollector(logging.Handler):
    """
    Collects the turn traces one session logs, and ignores every other log record.

    It is attached to the root logger for the length of one conversation. Filtering on the session ID
    keeps two conversations apart if they are ever run in the same process at the same time.
    """

    def __init__(self, session_id: int) -> None:
        super().__init__(level=logging.INFO)
        self._session_id = session_id
        self.traces: list[TurnTrace] = []

    def emit(self, record: logging.LogRecord) -> None:
        payload = getattr(record, TURN_TRACE_LOG_FIELD, None)
        if payload is None or getattr(record, SESSION_ID_LOG_FIELD, None) != self._session_id:
            return
        try:
            self.traces.append(TurnTrace.model_validate(payload))
        except Exception:  # pylint: disable=broad-except  # a logging handler must never break the run
            logger.exception("Could not read a turn trace from the logs; it is left out of the scoring.")

    def __enter__(self) -> "TurnTraceCollector":
        logging.getLogger().addHandler(self)
        return self

    def __exit__(self, *_: Any) -> None:
        logging.getLogger().removeHandler(self)


@dataclass
class ConversationRun:  # pylint: disable=too-many-instance-attributes  # everything one conversation produced
    """One finished conversation and everything the metrics are computed from."""
    persona: Persona
    repeat: int
    """Which run of this persona it was (1-based), since the same persona gives a different conversation each time."""
    flow_state: ConversationFlowState | None
    traces: list[TurnTrace]
    records: list[ConversationRecord]
    """The transcript, as the existing evaluation libraries store and save it."""
    experiences: list[ExperienceEntity]
    """The projected experiences, i.e. what the Skills Report and ``GET /experiences`` would show."""
    agent_types: list[str] = field(default_factory=list)
    """The agent that answered each turn, so routing can be asserted from the outside."""
    turn_latencies_s: list[float] = field(default_factory=list)
    completed: bool = False
    """``True`` when the conversation reached its end rather than running out of turns."""

    @property
    def flow_messages(self) -> list[str]:
        """What the harness said, turn by turn. Welcome and farewell messages are left out."""
        return [trace.guardrail.message for trace in self.traces if trace.guardrail is not None]

    @property
    def adapted_messages(self) -> list[str]:
        """The harness's own wording, i.e. the questions a style judge should score."""
        return [trace.guardrail.message for trace in self.traces
                if trace.guardrail is not None and trace.directive is not None
                and trace.directive.ask_mode != "fixed" and trace.directive.action != "CLOSE"]

    @property
    def user_messages(self) -> list[str]:
        """What the simulated jobseeker said, oldest first."""
        return [record.message for record in self.records if record.actor.name == "SIMULATED_USER"]


async def _link_pending_skills_after_conversation(
    state: ApplicationState,
    *,
    skill_linker_factory: Callable[[], ISkillLinker],
) -> ApplicationState:
    """Link any pending background skills once a live evaluation conversation has finished."""
    if state.conversation_flow_state is None or not state.conversation_flow_state.pending_skill_experience_ids:
        return state

    store = InMemoryApplicationStateStore()
    await store.save_state(state)
    result = await link_pending_experiences(
        state.conversation_flow_state,
        update_state=store.update_state,
        skill_linker=skill_linker_factory(),
        country_of_user=state.explore_experiences_director_state.country_of_user,
    )
    if result.failed_uuids:
        logger.warning(
            "Session %s: %d pending experience(s) failed skill linking after evaluation conversation: %s",
            state.session_id,
            len(result.failed_uuids),
            ", ".join(result.failed_uuids),
        )

    updated_state = await store.get_state(state.session_id)
    if updated_state is None or updated_state.conversation_flow_state is None:
        return state

    sync_linked_skills_to_explore_state(
        updated_state.conversation_flow_state,
        updated_state.explore_experiences_director_state,
    )
    return updated_state


async def run_conversation(persona: Persona,
                           *,
                           search_services: SearchServices,
                           experience_pipeline_config: ExperiencePipelineConfig,
                           session_id: int,
                           repeat: int = 1) -> ConversationRun:
    """
    Interview ``persona`` end to end, exactly as the chat endpoint would, and collect the result.

    Nothing is mocked: the welcome agent, the harness's two LLM stages and the skill linker all run
    for real. That is the point of this layer; the deterministic layer is where doubles belong.

    :param persona: The simulated jobseeker to interview.
    :param search_services: The taxonomy search services, from the ``setup_search_services`` fixture.
    :param experience_pipeline_config: The skill-linking pipeline configuration.
    :param session_id: A session ID unique to this run, used to tell the traces of two runs apart.
    :param repeat: Which run of this persona this is, for the report.
    """
    get_i18n_manager().set_locale(persona.locale)

    executor = E2EChatExecutor(session_id=session_id,
                               default_country_of_user=persona.country,
                               search_services=search_services,
                               experience_pipeline_config=experience_pipeline_config,
                               conversation_flow_id=persona.flow_id,
                               conversation_flow_region_context_id=persona.region_context_id)

    latencies: list[float] = []
    agent_types: list[str] = []
    completed = False

    async def execute_evaluated_agent(*, agent_input: AgentInput) -> AgentOutput:
        started_at = time.time()
        output = await executor.send_message(agent_input=agent_input)
        latencies.append(time.time() - started_at)
        agent_types.append(output.agent_type.name if output.agent_type else "UNKNOWN")
        return output

    def is_finished(*, agent_output: AgentOutput) -> bool:
        nonlocal completed
        completed = executor.conversation_is_complete(agent_output=agent_output)
        return completed

    with TurnTraceCollector(session_id) as collector:
        records = await conversation_generator.generate(
            max_iterations=persona.max_turns,
            execute_evaluated_agent=execute_evaluated_agent,
            execute_simulated_user=LLMSimulatedUser(system_instructions=persona.simulated_user_prompt),
            is_finished=is_finished)

    state = await _link_pending_skills_after_conversation(
        executor.get_application_state(),
        skill_linker_factory=lambda: PipelineSkillLinker(
            config=experience_pipeline_config,
            search_services=search_services,
        ),
    )
    return ConversationRun(persona=persona,
                           repeat=repeat,
                           flow_state=state.conversation_flow_state,
                           traces=collector.traces,
                           records=records,
                           experiences=[
                               es.experience
                               for es in state.explore_experiences_director_state.experiences_state.values()
                           ],
                           agent_types=agent_types,
                           turn_latencies_s=latencies,
                           completed=completed)
