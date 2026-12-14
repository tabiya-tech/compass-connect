"""
Experience-recording tools: ``add_experience``, ``add_responsibilities`` and ``update_experience``.

All three change the ledger in place and return a :class:`ToolResult`. The title-merge check in
``add_experience`` keeps duplicate experiences out of the ledger even when the Extractor restates
the same job across turns, and ``update_experience`` can either patch one experience or fold one
experience into another.
"""
import re

from app.conversation_flows.config.schemas import (
    ExperienceTypesConfig,
    FlowConfig,
    UNKNOWN_EXPERIENCE_TYPE,
)
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    HarnessExperience,
    HarnessSessionState,
    ToolResult,
    UpdateExperienceCall,
    next_experience_id,
)

_PUNCTUATION_PATTERN = re.compile(r"[^\w\s]+", flags=re.UNICODE)
_WHITESPACE_PATTERN = re.compile(r"\s+")


def normalize_title(title: str) -> str:
    """
    Lowercase, trim, collapse internal whitespace and strip punctuation.

    This is the string the title-merge check compares on, so two renderings of the same job
    (``"Selling tomatoes."`` and ``" selling  TOMATOES "``) collapse to the same key.
    """
    without_punctuation = _PUNCTUATION_PATTERN.sub(" ", title)
    collapsed = _WHITESPACE_PATTERN.sub(" ", without_punctuation).strip()
    return collapsed.lower()


def _dedupe_responsibilities(existing: list[str], incoming: list[str]) -> list[str]:
    """Return the items from ``incoming`` that are not already in ``existing``, case-insensitively, keeping their order."""
    seen = {normalize_title(entry) for entry in existing}
    added: list[str] = []
    for entry in incoming:
        key = normalize_title(entry)
        if not key or key in seen:
            continue
        seen.add(key)
        added.append(_WHITESPACE_PATTERN.sub(" ", entry).strip())
    return added


def _types_compatible(a: str, b: str) -> bool:
    """Two experience types can merge when they are equal or one of them is UNKNOWN."""
    return a == b or a == UNKNOWN_EXPERIENCE_TYPE or b == UNKNOWN_EXPERIENCE_TYPE


def _words_subset(a: str, b: str) -> bool:
    """``True`` when the words of one normalized title are a subset of the other's (non-empty)."""
    words_a = set(a.split())
    words_b = set(b.split())
    if not words_a or not words_b:
        return False
    return words_a <= words_b or words_b <= words_a


def _find_merge_target(state: HarnessSessionState, new_title: str, new_type: str) -> HarnessExperience | None:
    """
    The existing experience ``add_experience`` should merge into, or ``None`` when it should create a new one.

    Two experiences merge when their normalized titles are equal (or one's words are a subset of the
    other's) and their types are compatible.
    """
    normalized_new = normalize_title(new_title)
    if not normalized_new:
        return None
    for experience in state.experiences:
        normalized_existing = experience.normalized_title or normalize_title(experience.title)
        if normalized_existing == normalized_new and _types_compatible(experience.experience_type, new_type):
            return experience
        if _words_subset(normalized_existing, normalized_new) and _types_compatible(experience.experience_type, new_type):
            return experience
    return None


def _active_topic_id(state: HarnessSessionState, flow: FlowConfig) -> str | None:
    """The ID of the topic the planner is currently on, or ``None`` outside the topic list."""
    index = state.turn_tracking.active_topic_index
    topics = flow.topics
    if 0 <= index < len(topics):
        return topics[index].id
    return None


def add_experience(state: HarnessSessionState,
                   call: AddExperienceCall,
                   *,
                   types: ExperienceTypesConfig,
                   flow: FlowConfig) -> ToolResult:
    """
    Record a new experience, or merge it into an existing one when the titles match.

    Returns an ``ok=False`` result when ``experience_type`` is not in the catalog and is not ``"UNKNOWN"``.
    """
    if call.experience_type != UNKNOWN_EXPERIENCE_TYPE and call.experience_type not in types.type_ids:
        return ToolResult(
            ok=False,
            tool=call.tool,
            error=f"unknown experience_type {call.experience_type!r}; must be one of {list(types.type_ids)} or 'UNKNOWN'",
        )

    merge_target = _find_merge_target(state, call.title, call.experience_type)
    if merge_target is not None:
        added = _dedupe_responsibilities(merge_target.responsibilities, call.responsibilities)
        merge_target.responsibilities.extend(added)
        # If the incoming call has a known type and the target was UNKNOWN, adopt the known type.
        if merge_target.experience_type == UNKNOWN_EXPERIENCE_TYPE and call.experience_type != UNKNOWN_EXPERIENCE_TYPE:
            merge_target.experience_type = call.experience_type
        return ToolResult(ok=True, tool=call.tool, experience_id=merge_target.experience_id)

    experience = HarnessExperience(
        experience_id=next_experience_id(state),
        title=call.title.strip(),
        normalized_title=normalize_title(call.title),
        experience_type=call.experience_type,
        responsibilities=_dedupe_responsibilities([], call.responsibilities),
        reported_under_topic_id=_active_topic_id(state, flow),
        status="COLLECTING",
    )
    state.experiences.append(experience)
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)


def add_responsibilities(state: HarnessSessionState,
                         call: AddResponsibilitiesCall,
                         *,
                         types: ExperienceTypesConfig,  # noqa: ARG001 — kept for the uniform tool signature
                         flow: FlowConfig) -> ToolResult:  # noqa: ARG001 — kept for the uniform tool signature
    """Append new responsibilities to an existing experience, deduped case-insensitively."""
    del types, flow
    experience = state.find_experience(call.experience_id)
    if experience is None:
        return ToolResult(ok=False, tool=call.tool, error=f"unknown experience_id {call.experience_id!r}")
    added = _dedupe_responsibilities(experience.responsibilities, call.responsibilities)
    experience.responsibilities.extend(added)
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)


def update_experience(state: HarnessSessionState,
                      call: UpdateExperienceCall,
                      *,
                      types: ExperienceTypesConfig,
                      flow: FlowConfig) -> ToolResult:  # noqa: ARG001 — kept for the uniform tool signature
    """
    Change an experience's title and/or type, or merge it into another experience.

    When ``merge_into_id`` is set, the source experience's responsibilities and Q&A are moved into the
    target and the source is removed. Title and type changes also apply to the target in that case.
    """
    del flow
    experience = state.find_experience(call.experience_id)
    if experience is None:
        return ToolResult(ok=False, tool=call.tool, error=f"unknown experience_id {call.experience_id!r}")
    if call.experience_type is not None:
        if call.experience_type != UNKNOWN_EXPERIENCE_TYPE and call.experience_type not in types.type_ids:
            return ToolResult(
                ok=False,
                tool=call.tool,
                error=f"unknown experience_type {call.experience_type!r}; "
                      f"must be one of {list(types.type_ids)} or 'UNKNOWN'",
            )

    if call.merge_into_id is not None:
        if call.merge_into_id == call.experience_id:
            return ToolResult(ok=False, tool=call.tool, error="cannot merge an experience into itself")
        target = state.find_experience(call.merge_into_id)
        if target is None:
            return ToolResult(ok=False, tool=call.tool, error=f"unknown merge_into_id {call.merge_into_id!r}")
        added_responsibilities = _dedupe_responsibilities(target.responsibilities, experience.responsibilities)
        target.responsibilities.extend(added_responsibilities)
        target.questions_and_answers.extend(experience.questions_and_answers)
        if call.title is not None:
            target.title = call.title.strip()
            target.normalized_title = normalize_title(call.title)
        if call.experience_type is not None:
            target.experience_type = call.experience_type
        state.experiences.remove(experience)
        return ToolResult(ok=True, tool=call.tool, experience_id=target.experience_id)

    if call.title is not None:
        experience.title = call.title.strip()
        experience.normalized_title = normalize_title(call.title)
    if call.experience_type is not None:
        experience.experience_type = call.experience_type
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)
