"""Steps 5 to 7 of a turn: turn tracking, the skill-linking milestone and the finish reason."""
from app.conversation_flows.config.schemas import FlowConfig
from app.conversation_flows.stages.commit import QUESTION_MARK
from app.conversation_flows.stages.planner.diff import resolve_experience_id
from app.conversation_flows.state import FinishReason, ConversationFlowState, NextDirective, PlanResult, TurnTracking

EXPERIENCE_TARGET_KINDS = ("experience", "unknown_type")
"""The kinds of target whose ID is an experience ID."""


def apply_directive(state: ConversationFlowState,
                    directive: NextDirective,
                    flow: FlowConfig,
                    *,
                    experiences_merged: dict[str, str]) -> PlanResult:
    """
    Move the turn tracking on to ``directive`` and say which experiences to link and why the interview ends.

    :param experiences_merged: Source -> survivor, for every experience merged away this turn.
    """
    is_close = directive.action == "CLOSE"
    tracking = state.turn_tracking
    # Worked out first: the tracking still describes the previous question here.
    continues_experience = _continues_experience(tracking, directive, experiences_merged)

    tracking.phase = directive.phase
    if directive.phase in ("depth", "closing"):
        tracking.breadth_completed = True
    previous_target = tracking.current_target
    tracking.current_target = directive.target
    if previous_target is not None and directive.target is not None \
            and previous_target.kind == directive.target.kind and previous_target.id == directive.target.id:
        tracking.attempts_on_current_target += 1
    else:
        tracking.attempts_on_current_target = 0
    if directive.target is not None and directive.target.id in flow.topic_ids:
        tracking.active_topic_index = flow.topic_ids.index(directive.target.id)
    if directive.action == "ASK_TOPIC" and directive.target is not None and directive.target.id in state.topic_coverage:
        # A topic's attempts count the times it was asked, so the limit means the same for every topic.
        state.topic_coverage[directive.target.id].attempts += 1
    if not is_close:
        tracking.questions_used += 1

    return PlanResult(
        directive=directive.model_copy(update={"continues_experience": continues_experience}),
        experiences_to_link=_experiences_to_link(state, flow, is_close=is_close),
        finish_reason=_finish_reason(directive) if is_close else None,
    )


def _continues_experience(tracking: TurnTracking,
                          directive: NextDirective,
                          experiences_merged: dict[str, str]) -> bool:
    """Whether the previous question was about the experience ``directive`` is about, even if it asked for its type."""
    previous_target = tracking.current_target
    if (previous_target is None
            or directive.target_experience_id is None
            or previous_target.kind not in EXPERIENCE_TARGET_KINDS):
        return False
    if previous_target.kind == "unknown_type" and QUESTION_MARK not in (tracking.last_assistant_message or ""):
        # A clarification that could not be phrased is replaced by a message that asks nothing and names no experience.
        return False
    # An experience merged away this turn lives on in the one it was merged into.
    return resolve_experience_id(previous_target.id, experiences_merged) == directive.target_experience_id


def _experiences_to_link(state: ConversationFlowState, flow: FlowConfig, *, is_close: bool) -> list[str]:
    """
    Which experiences the orchestrator should run the skill linker on.

    Unlinked rather than "newly complete" so a linking failure is retried on the next turn.
    """
    trigger = flow.milestones.link_skills.trigger
    if trigger == "never":
        return []
    if is_close:
        # Last chance: everything still unlinked goes, finished or not.
        return [exp.experience_id for exp in state.experiences if not exp.skills_linked]
    if trigger == "on_interview_end":
        return []
    return [exp.experience_id for exp in state.experiences if exp.status == "COMPLETE" and not exp.skills_linked]


def _finish_reason(directive: NextDirective) -> FinishReason:
    if directive.reason == "budget_reached":
        return "budget_reached"
    if directive.reason == "user_requested_stop":
        return "user_requested_stop"
    return "all_goals_met"
