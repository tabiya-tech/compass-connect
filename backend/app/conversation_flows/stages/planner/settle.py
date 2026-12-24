"""
Step 2 of a turn: settle what the previous question achieved.

Records the question and answer on the experiences they were about, moves topic coverage along, closes
out depth and marks type clarifications done.
"""
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE, FlowConfig, TopicConfig
from app.conversation_flows.stages.planner.diff import experiences_fit_topic, resolve_experience_id
from app.conversation_flows.stages.planner.lookups import active_depth, complete, topic_by_id
from app.conversation_flows.state import ConversationFlowState, TurnDiff

ANSWERED = "answered"
"""Coverage reason: an experience of a type the topic covers was reported for it."""

ANSWERED_PROVISIONALLY = "answered_provisionally"
"""
Coverage reason: the only answer was an experience of a type not known yet. The topic is reopened if
the type later turns out to be one the topic does not cover.
"""

REOPENED_AFTER_CLARIFICATION = "reopened_after_clarification"
"""Coverage reason: a provisional answer turned out to be some other kind of work."""


def settle_previous_target(before: ConversationFlowState,
                           after: ConversationFlowState,
                           diff: TurnDiff,
                           user_message: str,
                           *,
                           flow: FlowConfig) -> None:
    """Record Q&A, move topic coverage along, close out depth and mark clarifications done."""
    target = before.turn_tracking.current_target
    target_id = resolve_experience_id(target.id, diff.experiences_merged) if target is not None else None
    _record_questions_and_answers(before, after, diff, user_message, target_id)
    _upgrade_indirect_topics(after, diff)
    if target is None:
        pass  # a broad opener asked about nothing in particular: there is no target to settle
    elif target.kind == "topic":
        _settle_topic(after, diff, topic_by_id(flow, target.id), flow)
    elif target.kind == "topic_follow_up":
        _settle_topic_follow_up(after, diff, target.id)
    elif target.kind == "unknown_type":
        _settle_unknown_type(after, target_id)
    elif target.kind == "experience":
        _settle_depth(after, diff, target_id, flow)
    _recheck_provisional_topics(after, flow)
    _complete_experiences_at_task_target(after, flow)


def _record_questions_and_answers(before: ConversationFlowState,
                                  after: ConversationFlowState,
                                  diff: TurnDiff,
                                  user_message: str,
                                  target_id: str | None) -> None:
    """
    Attach the (question, answer) pair to every experience this turn created, changed or asked about.

    An experience the question was about that was merged away this turn is represented by the
    experience it was merged into, so the exchange is kept, once.
    """
    question = before.turn_tracking.last_assistant_message
    if question is None:
        return
    touched = list(dict.fromkeys(diff.experiences_added + diff.experiences_updated))
    target = before.turn_tracking.current_target
    if target is not None and target.kind in ("experience", "unknown_type") and target_id and target_id not in touched:
        touched.append(target_id)
    for exp_id in touched:
        experience = after.find_experience(exp_id)
        if experience is not None:
            experience.questions_and_answers.append((question, user_message))


def _upgrade_indirect_topics(after: ConversationFlowState, diff: TurnDiff) -> None:
    """A topic the person volunteered an experience for, while we were asking about another one, becomes PARTIAL."""
    for topic_id in diff.topics_touched_indirectly:
        coverage = after.topic_coverage[topic_id]
        if coverage.status == "NOT_COVERED":
            coverage.status = "PARTIAL"
            coverage.reason = "volunteered_while_on_another_topic"


def _settle_topic(after: ConversationFlowState, diff: TurnDiff, topic: TopicConfig | None, flow: FlowConfig) -> None:
    """
    Mark the topic answered, or exhaust it once it has been asked as often as it may be.

    Attempts are counted when the question is asked (see :mod:`.apply`), so a non-answer only compares
    them with the limit: a limit of 1 allows no retry, and a limit of 2 allows one.
    """
    if topic is None:
        return
    coverage = after.topic_coverage[topic.id]
    if coverage.status in ("COVERED", "EXHAUSTED"):
        return
    if diff.addressed_current_target:
        coverage.status = "COVERED"
        confirmed = experiences_fit_topic(after, diff.experiences_added + diff.experiences_updated, topic.id,
                                          flow, unknown_counts=False)
        coverage.reason = ANSWERED if confirmed else ANSWERED_PROVISIONALLY
        return
    if coverage.attempts >= topic.max_discovery_attempts:
        coverage.status = "EXHAUSTED"
        coverage.reason = "max_discovery_attempts"


def _settle_topic_follow_up(after: ConversationFlowState, diff: TurnDiff, topic_id: str | None) -> None:
    if topic_id is None or topic_id not in after.topic_coverage:
        return
    coverage = after.topic_coverage[topic_id]
    coverage.follow_up_asked = True
    coverage.follow_up_count += 1
    if not diff.experiences_added:
        coverage.follow_up_dry = True


def _settle_unknown_type(after: ConversationFlowState, experience_id: str | None) -> None:
    """The clarification is one-shot: asked once, never asked again, whatever the answer was."""
    experience = after.find_experience(experience_id or "")
    if experience is not None:
        experience.unknown_type_clarified = True


def _settle_depth(after: ConversationFlowState, diff: TurnDiff, experience_id: str | None, flow: FlowConfig) -> None:
    experience = after.find_experience(experience_id or "")
    depth = active_depth(flow)
    if experience is None or depth is None:
        return
    experience.depth_questions_asked += 1
    if diff.tasks_added_by_exp.get(experience.experience_id):
        experience.attempts_without_new_info = 0
    else:
        experience.attempts_without_new_info += 1

    if depth.task_target is not None and len(experience.responsibilities) >= depth.task_target:
        complete(experience, "task_target")
    elif (depth.stop_when_no_new_info
          and experience.depth_questions_asked >= depth.min_questions_before_stop
          and experience.attempts_without_new_info >= depth.max_attempts_without_new_info):
        complete(experience, "no_new_info")
    elif experience.depth_questions_asked >= depth.questions_per_experience:
        complete(experience, "questions_per_experience")


def _recheck_provisional_topics(after: ConversationFlowState, flow: FlowConfig) -> None:
    """
    Confirm or reopen topics that an ``UNKNOWN`` experience answered.

    The topic is confirmed once an experience of a type it covers is in the ledger. It stays as it is
    while an unresolved ``UNKNOWN`` experience reported under it is still there. Otherwise the work turned
    out to be of another kind (or was merged away), so the topic is asked again.
    """
    for topic in flow.topics:
        coverage = after.topic_coverage[topic.id]
        if coverage.status != "COVERED" or coverage.reason != ANSWERED_PROVISIONALLY:
            continue
        if any(exp.experience_type in topic.covers for exp in after.experiences):
            coverage.reason = ANSWERED
        elif not any(exp.experience_type == UNKNOWN_EXPERIENCE_TYPE and exp.reported_under_topic_id == topic.id
                     for exp in after.experiences):
            coverage.status = "NOT_COVERED"
            coverage.reason = REOPENED_AFTER_CLARIFICATION


def _complete_experiences_at_task_target(after: ConversationFlowState, flow: FlowConfig) -> None:
    """Any experience that already meets ``task_target`` is complete, even if it was never the depth target."""
    depth = active_depth(flow)
    if depth is None or depth.task_target is None:
        return
    for experience in after.experiences:
        if experience.status == "COLLECTING" and len(experience.responsibilities) >= depth.task_target:
            complete(experience, "task_target")
