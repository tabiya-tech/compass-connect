"""Step 1 of a turn: what Stage 3 changed in the ledger."""
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE, FlowConfig
from app.conversation_flows.stages.planner.lookups import topic_by_id, topic_ids_by_experience_type
from app.conversation_flows.state import (
    ConversationFlowState,
    ToolCall,
    TurnDiff,
    UpdateExperienceCall,
)


def compute_diff(before: ConversationFlowState,
                 after: ConversationFlowState,
                 *,
                 flow: FlowConfig,
                 tool_calls: list[ToolCall] | None = None) -> TurnDiff:
    """
    What Stage 3 changed in the ledger.

    ``tool_calls`` are the Extractor's calls for this turn. Only their merges are read, to tell which
    experience took over one that is gone from ``after``.
    """
    before_by_id = {exp.experience_id: exp for exp in before.experiences}
    experiences_added: list[str] = []
    experiences_updated: list[str] = []
    tasks_added_by_exp: dict[str, list[str]] = {}

    for after_exp in after.experiences:
        before_exp = before_by_id.get(after_exp.experience_id)
        if before_exp is None:
            experiences_added.append(after_exp.experience_id)
            if after_exp.responsibilities:
                tasks_added_by_exp[after_exp.experience_id] = list(after_exp.responsibilities)
            continue
        new_tasks = after_exp.responsibilities[len(before_exp.responsibilities):]
        if new_tasks:
            tasks_added_by_exp[after_exp.experience_id] = list(new_tasks)
        if new_tasks or before_exp.title != after_exp.title or before_exp.experience_type != after_exp.experience_type:
            experiences_updated.append(after_exp.experience_id)

    experiences_retyped = [
        exp_id for exp_id in experiences_updated
        if before_by_id[exp_id].experience_type != after.find_experience(exp_id).experience_type
    ]
    experiences_merged = _experiences_merged(before, after, tool_calls or [])

    topics_newly_covered = [
        topic_id for topic_id, coverage in after.topic_coverage.items()
        if coverage.status == "COVERED" and before.topic_coverage[topic_id].status != "COVERED"
    ]

    return TurnDiff(
        experiences_added=experiences_added,
        experiences_updated=experiences_updated,
        tasks_added_by_exp=tasks_added_by_exp,
        experiences_merged=experiences_merged,
        topics_newly_covered=topics_newly_covered,
        topics_touched_indirectly=_topics_touched_indirectly(
            before, after, experiences_added + experiences_retyped, flow),
        addressed_current_target=_was_target_addressed(
            before, after, flow,
            experiences_added=experiences_added,
            experiences_retyped=experiences_retyped,
            tasks_added_by_exp=tasks_added_by_exp,
            experiences_merged=experiences_merged),
    )


def resolve_experience_id(experience_id: str | None, experiences_merged: dict[str, str]) -> str | None:
    """The experience that now holds ``experience_id``: itself, or the one it was merged into this turn."""
    seen: set[str] = set()
    while experience_id in experiences_merged and experience_id not in seen:
        seen.add(experience_id)
        experience_id = experiences_merged[experience_id]
    return experience_id


def _experiences_merged(before: ConversationFlowState,
                        after: ConversationFlowState,
                        tool_calls: list[ToolCall]) -> dict[str, str]:
    """Source -> survivor, for every merge this turn that took effect."""
    before_ids = {exp.experience_id for exp in before.experiences}
    after_ids = {exp.experience_id for exp in after.experiences}
    merged: dict[str, str] = {}
    for call in tool_calls:
        if not isinstance(call, UpdateExperienceCall) or call.merge_into_id is None:
            continue
        if call.experience_id in before_ids and call.experience_id not in after_ids:
            merged[call.experience_id] = call.merge_into_id
    # Keep only merges whose final survivor is still in the ledger.
    return {source: survivor for source in merged
            if (survivor := resolve_experience_id(source, merged)) in after_ids}


def _topics_touched_indirectly(before: ConversationFlowState,
                               after: ConversationFlowState,
                               experience_ids: list[str],
                               flow: FlowConfig) -> list[str]:
    """
    The topics, other than the one the previous question asked about, that this turn's new or newly
    typed experiences belong to.

    Only a question that named a topic excludes it: a broad opener or a breadth question asks about
    no topic in particular, so every topic an answer to it touches counts.
    """
    target = before.turn_tracking.current_target
    asked_topic_id = target.id if target is not None and target.kind in ("topic", "topic_follow_up") else None
    covers_by_type = topic_ids_by_experience_type(flow)
    touched: list[str] = []
    for exp_id in experience_ids:
        experience_type = after.find_experience(exp_id).experience_type
        for topic_id in covers_by_type.get(experience_type, ()):
            if topic_id != asked_topic_id and topic_id not in touched:
                touched.append(topic_id)
    return touched


def _was_target_addressed(before: ConversationFlowState,  # pylint: disable=too-many-arguments
                          after: ConversationFlowState,
                          flow: FlowConfig,
                          *,
                          experiences_added: list[str],
                          experiences_retyped: list[str],
                          tasks_added_by_exp: dict[str, list[str]],
                          experiences_merged: dict[str, str]) -> bool:
    """
    ``True`` when the person's answer moved the thing the previous question asked about.

    For a topic, a new experience of a type the topic covers (or of a type not known yet) answers it,
    and so does an experience already in the ledger that this turn gave a covered type or new
    responsibilities, e.g. an ``UNKNOWN`` job that the answer resolved into the paid work just asked about.
    """
    target = before.turn_tracking.current_target
    if target is None or target.id is None:
        return bool(experiences_added)
    if target.kind in ("topic", "topic_follow_up", "breadth"):
        if experiences_fit_topic(after, experiences_added, target.id, flow, unknown_counts=True):
            return True
        experiences_changed = list(dict.fromkeys(experiences_retyped + list(tasks_added_by_exp)))
        if experiences_fit_topic(after, experiences_changed, target.id, flow, unknown_counts=False):
            return True
        coverage = after.topic_coverage.get(target.id)
        return coverage is not None and coverage.status == "COVERED"
    # A target merged away this turn lives on in the experience it was merged into.
    target_id = resolve_experience_id(target.id, experiences_merged) or ""
    if target.kind == "experience":
        return target_id in tasks_added_by_exp
    # "unknown_type" is the only kind left that names something: a "closing" target has no id.
    after_exp = after.find_experience(target_id)
    return after_exp is not None and after_exp.experience_type != UNKNOWN_EXPERIENCE_TYPE


def experiences_fit_topic(state: ConversationFlowState,
                          experience_ids: list[str],
                          topic_id: str,
                          flow: FlowConfig,
                          *,
                          unknown_counts: bool) -> bool:
    """
    ``True`` when one of the experiences is of a type the topic covers.

    With ``unknown_counts``, an ``UNKNOWN`` experience counts too: it may still turn out to belong to the
    topic once its type is clarified. A topic the flow does not know accepts any experience.
    """
    topic = topic_by_id(flow, topic_id)
    for exp_id in experience_ids:
        experience = state.find_experience(exp_id)
        if experience is None:
            continue
        if topic is None or experience.experience_type in topic.covers:
            return True
        if unknown_counts and experience.experience_type == UNKNOWN_EXPERIENCE_TYPE:
            return True
    return False
