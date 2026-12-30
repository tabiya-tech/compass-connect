"""
Experience-recording tools: ``add_experience`` and ``update_experience``.

Both change the ledger in place and return a :class:`ToolResult`. The title-merge check in
``add_experience`` keeps duplicate experiences out of the ledger even when the Extractor restates
the same job across turns, and ``update_experience`` can either patch one experience or fold one
experience into another. Adding responsibilities to an experience already in the ledger is its own
tool, in :mod:`~app.conversation_flows.tools.responsibilities`.
"""
from app.conversation_flows.config.schemas import (
    ExperienceTypesConfig,
    FlowConfig,
    UNKNOWN_EXPERIENCE_TYPE,
)
from app.conversation_flows.state import (
    EXPERIENCE_DETAIL_FIELDS,
    AddExperienceCall,
    ConversationFlowExperience,
    ConversationFlowState,
    ToolResult,
    UpdateExperienceCall,
    next_experience_id,
)
from app.conversation_flows.tools.responsibilities import dedupe_responsibilities

_EDGE_PUNCTUATION = ".,;:!?\"'()[]{}"
"""Stripped from either end of each word of a title. Punctuation inside a word (``C++``, ``C#``, ``part-time``) is kept."""


def normalize_title(title: str) -> str:
    """
    Case-fold, collapse whitespace and strip the punctuation around each word.

    This is the string the title-merge check compares on, so two renderings of the same job
    (``"Selling tomatoes."`` and ``" selling  TOMATOES "``) collapse to the same key, while titles that
    differ only in meaningful punctuation (``"C++ developer"`` and ``"C# developer"``) stay apart.
    """
    words = (word.strip(_EDGE_PUNCTUATION) for word in title.casefold().split())
    return " ".join(word for word in words if word)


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


def _find_merge_target(state: ConversationFlowState, new_title: str, new_type: str) -> ConversationFlowExperience | None:
    """
    The existing experience ``add_experience`` should merge into, or ``None`` when it should create a new one.

    Two experiences merge when their types are compatible and their normalized titles are equal or
    one's words are a subset of the other's. An exact title match always wins over a subset match, so
    ``"School bus driver"`` lands on itself and not on an earlier ``"Driver"``.
    """
    normalized_new = normalize_title(new_title)
    if not normalized_new:
        return None
    compatible = [(experience, experience.normalized_title or normalize_title(experience.title))
                  for experience in state.experiences
                  if _types_compatible(experience.experience_type, new_type)]
    exact = next((experience for experience, normalized in compatible if normalized == normalized_new), None)
    if exact is not None:
        return exact
    return next((experience for experience, normalized in compatible if _words_subset(normalized, normalized_new)), None)


def _reported_under_topic_id(state: ConversationFlowState) -> str | None:
    """
    The topic the question being answered was about, or ``None`` when it named none.

    A topic question or its follow-up names its topic. A depth or type-clarification question is about
    an experience, so a new experience mentioned in its answer belongs to that experience's topic. A
    broad opener, a breadth question or the closing names no topic, so the experience is left unassigned
    rather than given to whichever topic happens to be first.
    """
    target = state.turn_tracking.current_target
    if target is None or target.id is None:
        return None
    if target.kind in ("topic", "topic_follow_up"):
        return target.id
    if target.kind in ("experience", "unknown_type"):
        experience = state.find_experience(target.id)
        return experience.reported_under_topic_id if experience is not None else None
    return None


def _record_details(experience: ConversationFlowExperience,
                    source: AddExperienceCall | UpdateExperienceCall | ConversationFlowExperience,
                    *,
                    overwrite: bool) -> None:
    """
    Copy the company, location and timeline ``source`` has onto ``experience``.

    A detail ``source`` does not have never clears a recorded one. One that is already recorded is replaced only
    with ``overwrite``, which is for a call that is about this very experience.
    """
    for field in EXPERIENCE_DETAIL_FIELDS:
        detail = (getattr(source, field) or "").strip()
        if detail and (overwrite or not getattr(experience, field)):
            setattr(experience, field, detail)


def add_experience(state: ConversationFlowState,
                   call: AddExperienceCall,
                   *,
                   types: ExperienceTypesConfig,
                   flow: FlowConfig) -> ToolResult:  # noqa: ARG001 — kept for the uniform tool signature
    """
    Record a new experience, or merge it into an existing one when the titles match.

    Returns an ``ok=False`` result when ``experience_type`` is not in the catalog and is not ``"UNKNOWN"``.
    """
    del flow
    if call.experience_type != UNKNOWN_EXPERIENCE_TYPE and call.experience_type not in types.type_ids:
        return ToolResult(
            ok=False,
            tool=call.tool,
            error=f"unknown experience_type {call.experience_type!r}; must be one of {list(types.type_ids)} or 'UNKNOWN'",
        )

    merge_target = _find_merge_target(state, call.title, call.experience_type)
    if merge_target is not None:
        added = dedupe_responsibilities(merge_target.responsibilities, call.responsibilities)
        merge_target.responsibilities.extend(added)
        # If the incoming call has a known type and the target was UNKNOWN, adopt the known type.
        if merge_target.experience_type == UNKNOWN_EXPERIENCE_TYPE and call.experience_type != UNKNOWN_EXPERIENCE_TYPE:
            merge_target.experience_type = call.experience_type
        _record_details(merge_target, call, overwrite=False)
        return ToolResult(ok=True, tool=call.tool, experience_id=merge_target.experience_id)

    experience = ConversationFlowExperience(
        experience_id=next_experience_id(state),
        title=call.title.strip(),
        normalized_title=normalize_title(call.title),
        experience_type=call.experience_type,
        responsibilities=dedupe_responsibilities([], call.responsibilities),
        reported_under_topic_id=_reported_under_topic_id(state),
        status="COLLECTING",
    )
    _record_details(experience, call, overwrite=True)
    state.experiences.append(experience)
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)


def update_experience(state: ConversationFlowState,
                      call: UpdateExperienceCall,
                      *,
                      types: ExperienceTypesConfig,
                      flow: FlowConfig) -> ToolResult:  # noqa: ARG001 — kept for the uniform tool signature
    """
    Change an experience's title, type or details, or merge it into another experience.

    When ``merge_into_id`` is set, the source experience's responsibilities, Q&A and the details the target
    lacks are moved into the target and the source is removed. Changes in the call also apply to the target in that case.
    Without a type change, a target whose type is ``UNKNOWN`` takes the source's known type, so the merge
    never loses what we knew about the work.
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
        added_responsibilities = dedupe_responsibilities(target.responsibilities, experience.responsibilities)
        target.responsibilities.extend(added_responsibilities)
        target.questions_and_answers.extend(experience.questions_and_answers)
        if call.title is not None:
            target.title = call.title.strip()
            target.normalized_title = normalize_title(call.title)
        if call.experience_type is not None:
            target.experience_type = call.experience_type
        elif target.experience_type == UNKNOWN_EXPERIENCE_TYPE:
            target.experience_type = experience.experience_type
        _record_details(target, experience, overwrite=False)
        _record_details(target, call, overwrite=True)
        state.experiences.remove(experience)
        return ToolResult(ok=True, tool=call.tool, experience_id=target.experience_id)

    if call.title is not None:
        experience.title = call.title.strip()
        experience.normalized_title = normalize_title(call.title)
    if call.experience_type is not None:
        experience.experience_type = call.experience_type
    _record_details(experience, call, overwrite=True)
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)
