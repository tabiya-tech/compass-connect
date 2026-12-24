"""
Steps 3 and 4 of a turn: the hard stops, then the priority cascade (spec section 5.3 step 4).

The cascade tries, in order: the reserve deadline, a rephrase, a type clarification, and finally the
flow's strategy (``by_topic``, ``one_experience_at_a_time`` or ``breadth_first``).
"""
from app.conversation_flows.config.schemas import (
    UNKNOWN_EXPERIENCE_TYPE,
    BreadthConfig,
    BreadthEndCondition,
    FlowConfig,
    TopicConfig,
)
from app.conversation_flows.stages.planner.depth import depth_anywhere, depth_in_topic
from app.conversation_flows.stages.planner.directives import (
    ask_breadth,
    ask_topic,
    ask_topic_follow_up,
    clarify_type,
    close,
    rephrase_topic,
)
from app.conversation_flows.stages.planner.lookups import active_topic, pending_topics, topic_by_id
from app.conversation_flows.state import ExtractionResult, ConversationFlowState, NextDirective, TurnDiff


def check_hard_stops(state: ConversationFlowState,
                     extraction: ExtractionResult,
                     flow: FlowConfig) -> NextDirective | None:
    """Close when the budget is spent or the person asked to stop."""
    if state.turn_tracking.questions_remaining == 0:
        return close(flow, "budget_reached")
    if extraction.intent == "USER_REQUESTED_STOP":
        return close(flow, "user_requested_stop")
    return None


def priority_cascade(state: ConversationFlowState,
                     extraction: ExtractionResult,
                     diff: TurnDiff,
                     flow: FlowConfig) -> NextDirective:
    """
    The next move, by priority.

    The reserve deadline comes first, so no optional question (a rephrase or a type clarification)
    can take a slot the pending topics need.
    """
    return (_reserve_deadline(state, extraction, diff, flow)
            or _rephrase_topic(state, extraction, diff, flow)
            or _clarify_unknown_type(state, flow)
            or _run_strategy(state, flow))


def _rephrase_candidate(state: ConversationFlowState,
                        extraction: ExtractionResult,
                        diff: TurnDiff,
                        flow: FlowConfig) -> TopicConfig | None:
    """The topic the person asked us to explain, if it may still be asked."""
    if extraction.intent != "ASKED_CLARIFICATION" or diff.addressed_current_target:
        return None
    target = state.turn_tracking.current_target
    if target is None or target.kind != "topic":
        return None
    topic = topic_by_id(flow, target.id)
    if topic is None or state.topic_coverage[topic.id].status == "EXHAUSTED":
        return None
    return topic


def _rephrase_topic(state: ConversationFlowState,
                    extraction: ExtractionResult,
                    diff: TurnDiff,
                    flow: FlowConfig) -> NextDirective | None:
    """The person asked what we meant: ask the same topic again, in our own words."""
    topic = _rephrase_candidate(state, extraction, diff, flow)
    return rephrase_topic(topic) if topic is not None else None


def _clarify_unknown_type(state: ConversationFlowState, flow: FlowConfig) -> NextDirective | None:
    """One question, once per experience, to resolve an UNKNOWN type."""
    clarify = flow.strategy.clarify_unknown_type
    if clarify is None or not clarify.enabled:
        return None
    experience = next((exp for exp in state.experiences
                       if exp.experience_type == UNKNOWN_EXPERIENCE_TYPE and not exp.unknown_type_clarified), None)
    return clarify_type(experience, clarify) if experience is not None else None


def _reserve_deadline(state: ConversationFlowState,
                      extraction: ExtractionResult,
                      diff: TurnDiff,
                      flow: FlowConfig) -> NextDirective | None:
    """
    Force the pending topics out before the budget gets too tight to ask them all and keep the reserve.

    A topic not asked yet goes before a retry of one that was, so a retry never takes the slot another
    topic needs. When the topic due is the one the person just asked us to explain, it is rephrased.
    """
    reserve = flow.strategy.reserve_questions_after_topics
    if reserve is None:
        return None
    pending = pending_topics(flow, state)
    if not pending or state.turn_tracking.questions_remaining > len(pending) + reserve:
        return None
    due = next((topic for topic in pending if state.topic_coverage[topic.id].attempts == 0), pending[0])
    if due == _rephrase_candidate(state, extraction, diff, flow):
        return rephrase_topic(due, reason="reserve_deadline")
    return ask_topic(due, state, reason="reserve_deadline")


# ==============================================================================
# Strategies (spec section 5.3 step 4.5)
# ==============================================================================

def _run_strategy(state: ConversationFlowState, flow: FlowConfig) -> NextDirective:
    if flow.strategy.order == "breadth_first":
        # The schema guarantees a flow with this order has an enabled breadth block.
        return _run_breadth_first(state, flow.breadth, flow)
    # by_topic and one_experience_at_a_time walk the topics the same way; they differ only in
    # whether the topic follow-up comes before depth (by_topic) or after it (one_experience_at_a_time).
    return _run_by_topic(state, flow, follow_up_before_depth=flow.strategy.order == "by_topic")


def _run_by_topic(state: ConversationFlowState, flow: FlowConfig, *, follow_up_before_depth: bool) -> NextDirective:
    pending = pending_topics(flow, state)
    topic = active_topic(flow, state)

    if topic is not None and topic in pending:
        return ask_topic(topic, state, reason="topic_unasked")

    if topic is not None:
        steps = (_topic_follow_up, depth_in_topic) if follow_up_before_depth else (depth_in_topic, _topic_follow_up)
        for step in steps:
            directive = step(state, topic, flow)
            if directive is not None:
                return directive

    if pending:
        return ask_topic(pending[0], state, reason="topic_unasked")

    # End-of-topics sweep: finish any experience still being collected, wherever it was reported.
    return depth_anywhere(state, flow) or close(flow, "all_goals_met")


def _topic_follow_up(state: ConversationFlowState, topic: TopicConfig, flow: FlowConfig) -> NextDirective | None:
    """The one "anything else?" question per topic. Repeats only while the flow keeps finding new experiences."""
    follow_up = flow.strategy.topic_follow_up
    if follow_up is None:
        return None
    coverage = state.topic_coverage[topic.id]
    if coverage.follow_up_dry:
        return None
    if coverage.follow_up_asked and flow.strategy.order != "one_experience_at_a_time":
        return None
    if not any(exp.reported_under_topic_id == topic.id for exp in state.experiences):
        return None
    return ask_topic_follow_up(follow_up, topic)


def _run_breadth_first(state: ConversationFlowState, breadth: BreadthConfig, flow: FlowConfig) -> NextDirective:
    if not _breadth_phase_over(state, breadth, flow):
        pending = pending_topics(flow, state)
        if pending:
            return ask_topic(pending[0], state, reason="topic_unasked", phase="breadth")
        return ask_breadth()
    return depth_anywhere(state, flow) or close(flow, "all_goals_met")


def _breadth_phase_over(state: ConversationFlowState, breadth: BreadthConfig, flow: FlowConfig) -> bool:
    """
    Breadth is over once its question budget is spent, or once every ``ends_early_when`` condition holds.

    In a ``breadth_first`` flow every question before depth belongs to the breadth phase, so
    ``questions_used`` is the breadth question count.
    """
    # Once the interview has moved on to depth it never goes back to collecting, even when a later
    # discovery-phase directive (a reserved topic, a rephrase, a type clarification) changes the phase.
    if state.turn_tracking.breadth_completed or state.turn_tracking.phase in ("depth", "closing"):
        return True
    if state.turn_tracking.questions_used >= breadth.max_questions:
        return True
    if not breadth.ends_early_when or not state.experiences:
        return False
    return all(_breadth_condition_met(state, condition, breadth, flow) for condition in breadth.ends_early_when)


def _breadth_condition_met(state: ConversationFlowState,
                           condition: BreadthEndCondition,
                           breadth: BreadthConfig,
                           flow: FlowConfig) -> bool:
    if condition == "all_topics_asked":
        return not pending_topics(flow, state)
    if condition == "all_experiences_have_tasks":
        return all(len(exp.responsibilities) >= breadth.tasks_per_experience for exp in state.experiences)
    if condition == "all_experiences_asked":
        return all(exp.questions_and_answers for exp in state.experiences)
    # agent_done: only the Interviewer's own say-so counts. Until it gives one, breadth stays open.
    return state.turn_tracking.interviewer_breadth_done
