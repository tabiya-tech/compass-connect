"""
Builders the Stage 3/4/6 tests share: a flow bundle with field overrides, a session state and a fake
extraction result. Everything is built in memory from the real bundled YAML, so a test reads like the
flow it exercises and a spec change shows up as a test change.
"""
from dataclasses import replace
from typing import Any

from app.conversation_flows.config.loader import FlowBundle, clear_spec_cache, load_flow_bundle
from app.conversation_flows.config.schemas import FlowConfig
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    CurrentTarget,
    ExperienceStatus,
    ExtractionIntent,
    ExtractionResult,
    HarnessExperience,
    HarnessSessionState,
    NextDirective,
    Phase,
    PlanResult,
    ToolCall,
    next_experience_id,
)

LITE_FLOW_ID = "compass_lite"
BREADTH_FIRST_FLOW_ID = "compass_lite_breadth_first"
REGION_CONTEXT_ID = "kenya_en"

# The ids the bundled specs declare. Tests name them rather than repeating the strings, so a spec
# rename shows up in one place.
WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
SELF = "SELF_EMPLOYMENT"
UNPAID = "UNSEEN_UNPAID"

PAID_TOPIC = "paid_for_someone_else"
OWN_ACCOUNT_TOPIC = "own_account"
UNPAID_TOPIC = "unpaid"


def load_bundle(flow_id: str = LITE_FLOW_ID) -> FlowBundle:
    """The real bundled flow, straight off disk."""
    clear_spec_cache()
    return load_flow_bundle(flow_id, REGION_CONTEXT_ID)


def make_bundle(flow_id: str = LITE_FLOW_ID, **overrides: Any) -> FlowBundle:
    """
    The bundled flow with top-level ``FlowConfig`` fields replaced.

    Nested blocks are replaced whole, e.g.
    ``make_bundle(strategy=given_strategy(order="breadth_first"))`` or
    ``make_bundle(topics=bundle.flow.config.topics[:1])``.
    """
    bundle = load_bundle(flow_id)
    if not overrides:
        return bundle
    flow_config = FlowConfig.model_validate({**bundle.flow.config.model_dump(), **overrides})
    return replace(bundle, flow=replace(bundle.flow, config=flow_config))


def make_state(bundle: FlowBundle,  # pylint: disable=too-many-arguments  # a builder: every field is an opt-in
               *,
               session_id: int = 1,
               experiences: list[HarnessExperience] | None = None,
               questions_used: int = 0,
               phase: Phase = "discovery",
               active_topic_index: int = 0,
               current_target: CurrentTarget | None = None,
               last_assistant_message: str | None = "The previous question?") -> HarnessSessionState:
    """A session state partway through an interview, with the experiences a test needs."""
    state = HarnessSessionState.new(session_id=session_id, bundle=bundle)
    state.turn_tracking.questions_used = questions_used
    state.turn_tracking.phase = phase
    state.turn_tracking.active_topic_index = active_topic_index
    state.turn_tracking.current_target = current_target
    state.turn_tracking.last_assistant_message = last_assistant_message
    for experience in experiences or []:
        experience.experience_id = next_experience_id(state)
        state.experiences.append(experience)
    return state


def make_experience(title: str,  # pylint: disable=too-many-arguments  # a builder: every field is an opt-in
                    experience_type: str,
                    *,
                    responsibilities: list[str] | None = None,
                    reported_under_topic_id: str | None = None,
                    status: ExperienceStatus = "COLLECTING",
                    depth_questions_asked: int = 0,
                    unknown_type_clarified: bool = False,
                    skills_linked: bool = False) -> HarnessExperience:
    """An experience whose ID :func:`make_state` hands out when it is added to the ledger."""
    return HarnessExperience(
        experience_id="exp_placeholder",
        title=title,
        experience_type=experience_type,
        responsibilities=responsibilities or [],
        reported_under_topic_id=reported_under_topic_id,
        status=status,
        depth_questions_asked=depth_questions_asked,
        unknown_type_clarified=unknown_type_clarified,
        skills_linked=skills_linked,
    )


def fake_extraction(*calls: ToolCall,
                    intent: ExtractionIntent = "PROVIDED_TARGET_INFO",
                    is_error_turn: bool = False) -> ExtractionResult:
    """What Stage 2 would have returned, without calling an LLM."""
    return ExtractionResult(
        reasoning="test extraction",
        intent=intent,
        tool_calls=list(calls),
        is_error_turn=is_error_turn,
    )


def added(title: str, experience_type: str, *responsibilities: str) -> AddExperienceCall:
    """An ``add_experience`` call, for scripted conversations."""
    return AddExperienceCall(title=title, experience_type=experience_type, responsibilities=list(responsibilities))


class ScriptedConversation:
    """
    Drives a whole interview through the planner with no LLM, the way the orchestrator will in PR 4.

    It runs the opener, then one turn per answer, keeping the bookkeeping the orchestrator owns
    (``last_assistant_message`` and ``previous_questions``) so the planner sees a realistic state.
    ``trace`` holds one ``(action, reason, target_id)`` triple per directive, opener first.
    """

    def __init__(self, bundle: FlowBundle) -> None:
        # Imported here so the fixtures module stays importable from the tools tests.
        from app.conversation_flows.stages.planner import YamlFlowPlanner  # pylint: disable=import-outside-toplevel
        from app.conversation_flows.stages.record import record  # pylint: disable=import-outside-toplevel

        self._record = record
        self.bundle = bundle
        self.planner = YamlFlowPlanner(bundle)
        self.state = make_state(bundle, last_assistant_message=None)
        self.plans: list[PlanResult] = []
        self.directive = self.planner.plan_opener(self.state)
        self.trace: list[tuple[str, str, str | None]] = [self._traced(self.directive)]
        self._remember(self.directive)

    def answer(self, message: str, extraction: ExtractionResult) -> NextDirective:
        """One user turn: record what the Extractor read, then plan the next move."""
        state_before = self.state.snapshot()
        self._record(self.state, extraction, self.bundle)
        plan = self.planner.plan_turn(state_before=state_before, state_after=self.state,
                                      extraction=extraction, user_message=message)
        self.plans.append(plan)
        self.directive = plan.directive
        self.trace.append(self._traced(plan.directive))
        self._remember(plan.directive)
        return plan.directive

    def answer_about_the_current_experience(self, message: str, *tasks: str) -> NextDirective:
        """A depth answer: the responsibilities land on whichever experience the last question was about."""
        experience_id = self.directive.target_experience_id or ""
        return self.answer(message, fake_extraction(
            AddResponsibilitiesCall(experience_id=experience_id, responsibilities=list(tasks))))

    def interviewer_says_breadth_is_done(self) -> None:
        """What the orchestrator records when the Interviewer judges the breadth phase complete."""
        self.state.turn_tracking.interviewer_breadth_done = True

    def answer_with_nothing(self, message: str = "No, that is all") -> NextDirective:
        """An answer that reports no new work."""
        return self.answer(message, fake_extraction(intent="NO_MORE_INFO"))

    def _remember(self, directive: NextDirective) -> None:
        self.state.turn_tracking.last_assistant_message = directive.base_text or f"<{directive.action}>"
        if directive.base_text and directive.action != "CLOSE":
            self.state.turn_tracking.previous_questions.append(directive.base_text)

    @staticmethod
    def _traced(directive: NextDirective) -> tuple[str, str, str | None]:
        return directive.action, directive.reason, directive.target.id if directive.target else None
