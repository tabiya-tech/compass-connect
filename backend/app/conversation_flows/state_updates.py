"""
Pure builders for targeted MongoDB updates to ``conversation_flow_state``.

Instead of overwriting the entire :class:`~app.conversation_flows.state.ConversationFlowState` document on
every turn, turns diff ``state_before`` against ``state_after`` and emit only changed paths, while
background skill linking emits an atomic ``$set`` on the linked experience's skill fields only.
"""
from datetime import datetime
from typing import Any

from app.agent.experience.experience_entity import ExperienceEntity
from app.agent.explore_experiences_agent_director import DiveInPhase
from app.application_state import StateUpdate
from app.conversation_flows.state import ConversationFlowExperience, ConversationFlowState
from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity
from common_libs.time_utilities import get_now, truncate_microseconds

_EXCLUDED_TOP_LEVEL_FIELDS = frozenset({"session_id", "experiences", "turn_revision", "created_at", "updated_at"})
_TOP_LEVEL_DIFF_FIELDS = tuple(
    field for field in ConversationFlowState.model_fields.keys()
    if field not in _EXCLUDED_TOP_LEVEL_FIELDS
)
_EXPERIENCE_FIELDS = tuple(ConversationFlowExperience.model_fields.keys())
_SKILL_LINKING_INPUT_FIELDS = frozenset({
    "title",
    "experience_type",
    "responsibilities",
    "questions_and_answers",
    "company",
    "location",
    "timeline",
})


def _counter_filter(expected_count: int) -> dict[str, Any]:
    """Match a stored counter. A document saved before the counter existed has none, which counts as 0."""
    return {"$in": [0, None] if expected_count == 0 else [expected_count]}


def diff_flow_state(before: ConversationFlowState,
                    after: ConversationFlowState,
                    *,
                    updated_at: datetime | None = None) -> StateUpdate | None:
    """
    Compute the minimal :class:`StateUpdate` to move ``before`` to ``after`` in ``conversation_flow_state``.

    Pure function: neither ``before`` nor ``after`` is mutated. Never emits ``session_id`` or ``created_at``.
    Only emits ``experiences.<uuid>.<field>`` for fields that actually changed, so skill fields written
    concurrently by background linking are never overwritten by a turn that did not touch them. Returns
    ``None`` when nothing changed.

    The update increments ``turn_revision`` and must match the revision ``before`` was loaded with, so applying it
    raises :class:`~app.application_state.StateConflictError` when another turn was saved in between.
    """
    before_dump = before.model_dump()
    after_dump = after.model_dump()

    set_fields: dict[str, Any] = {}
    unset_fields: list[str] = []

    for field in _TOP_LEVEL_DIFF_FIELDS:
        if before_dump[field] != after_dump[field]:
            set_fields[field] = after_dump[field]

    before_exps = {exp["uuid"]: exp for exp in before_dump["experiences"]}
    after_exps = {exp["uuid"]: exp for exp in after_dump["experiences"]}

    for exp_uuid, after_exp in after_exps.items():
        before_exp = before_exps.get(exp_uuid)
        if before_exp is None:
            set_fields[f"experiences.{exp_uuid}"] = after_exp
            continue
        for field in _EXPERIENCE_FIELDS:
            if before_exp[field] != after_exp[field]:
                set_fields[f"experiences.{exp_uuid}.{field}"] = after_exp[field]
        if any(before_exp[field] != after_exp[field] for field in _SKILL_LINKING_INPUT_FIELDS):
            set_fields[f"experiences.{exp_uuid}.linking_input_version"] = before_exp["linking_input_version"] + 1
            # Leave skill_linking_status untouched so a concurrent worker's committed LINKED status is preserved,
            # while any still-in-flight worker on older inputs is blocked by linking_input_version and linking_started_at.
            if before_exp["skill_linking_status"] == "PENDING":
                set_fields[f"experiences.{exp_uuid}.linking_started_at"] = None
                set_fields[f"experiences.{exp_uuid}.linking_attempts"] = 0

    for exp_uuid in before_exps:
        if exp_uuid not in after_exps:
            unset_fields.append(f"experiences.{exp_uuid}")

    if not set_fields and not unset_fields:
        return None

    set_fields["turn_revision"] = before.turn_revision + 1
    set_fields["updated_at"] = updated_at or truncate_microseconds(get_now())

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        unset_fields=unset_fields,
        filter_conditions={"turn_revision": _counter_filter(before.turn_revision)},
        require_match=True,
    )


def apply_flow_state_bookkeeping(state: ConversationFlowState, update: StateUpdate) -> None:
    """
    Mirror the bookkeeping fields emitted by :func:`diff_flow_state` onto ``state`` after the update succeeds.

    ``diff_flow_state`` stays pure so a failed or conflicted write never mutates ``state``; calling this after
    persistence ensures the turn response sees reset linking attempts and cleared leases immediately.
    """
    if "turn_revision" in update.set_fields:
        state.turn_revision = update.set_fields["turn_revision"]
    for experience in state.experiences:
        prefix = f"experiences.{experience.uuid}."
        if f"{prefix}linking_input_version" in update.set_fields:
            experience.linking_input_version = update.set_fields[f"{prefix}linking_input_version"]
        if f"{prefix}linking_started_at" in update.set_fields:
            experience.linking_started_at = update.set_fields[f"{prefix}linking_started_at"]
        if f"{prefix}linking_attempts" in update.set_fields:
            experience.linking_attempts = update.set_fields[f"{prefix}linking_attempts"]


def claim_skill_linking_update(experience_uuid: str,
                               *,
                               started_at: datetime,
                               stale_before: datetime,
                               expected_input_version: int | None = None,
                               expected_attempts: int = 0) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` claiming the background skill-linking lease for one experience.

    Only matches when the experience exists, is not yet ``LINKED``, has no active lease (missing,
    ``None``, or older than ``stale_before``), was attempted ``expected_attempts`` times, and (when provided)
    matches ``expected_input_version``. Counts the new attempt in the same write.
    """
    lease_field = f"experiences.{experience_uuid}.linking_started_at"
    attempts_field = f"experiences.{experience_uuid}.linking_attempts"
    filter_conditions: dict[str, Any] = {
        f"experiences.{experience_uuid}": {"$exists": True},
        f"experiences.{experience_uuid}.skill_linking_status": {"$ne": "LINKED"},
        "$or": [
            {lease_field: {"$exists": False}},
            {lease_field: {"$eq": None}},
            {lease_field: {"$lt": stale_before}},
        ],
        attempts_field: _counter_filter(expected_attempts),
    }
    if expected_input_version is not None:
        filter_conditions[f"experiences.{experience_uuid}.linking_input_version"] = _counter_filter(
            expected_input_version
        )
    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields={
            lease_field: started_at,
            attempts_field: expected_attempts + 1,
            "updated_at": started_at,
        },
        filter_conditions=filter_conditions,
    )


def release_skill_linking_update(experience_uuid: str,
                                 *,
                                 started_at: datetime,
                                 updated_at: datetime | None = None) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` releasing a background skill-linking lease after a failure.

    Only clears ``linking_started_at`` if it still matches ``started_at``, so a failed worker never
    clobbers a newer lease claimed by another worker.
    """
    lease_field = f"experiences.{experience_uuid}.linking_started_at"
    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields={
            lease_field: None,
            "updated_at": updated_at or truncate_microseconds(get_now()),
        },
        filter_conditions={
            f"experiences.{experience_uuid}": {"$exists": True},
            lease_field: {"$eq": started_at},
        },
    )


def linked_skills_update(experience_uuid: str,  # pylint: disable=too-many-arguments
                         *,
                         top_skills: list[SkillEntity],
                         remaining_skills: list[SkillEntity],
                         normalized_title: str | None,
                         started_at: datetime | None = None,
                         expected_input_version: int | None = None,
                         updated_at: datetime | None = None) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` writing background-linked skills for one experience.

    Guarded by ``experiences.<uuid>: {$exists: True}`` and ``experiences.<uuid>.skill_linking_status: {$ne: "LINKED"}``
    so a late result for an experience that was merged away, belongs to a reset session, or was already linked
    (e.g. by a closing turn) is a safe no-op. When ``started_at`` and/or ``expected_input_version`` are provided,
    also requires that this worker still owns the active lease and that linker inputs have not been revised.
    """
    set_fields: dict[str, Any] = {
        f"experiences.{experience_uuid}.top_skills": [skill.model_dump() for skill in top_skills],
        f"experiences.{experience_uuid}.remaining_skills": [skill.model_dump() for skill in remaining_skills],
        f"experiences.{experience_uuid}.skill_linking_status": "LINKED",
        f"experiences.{experience_uuid}.linking_started_at": None,
        "updated_at": updated_at or truncate_microseconds(get_now()),
    }
    if normalized_title:
        set_fields[f"experiences.{experience_uuid}.normalized_title"] = normalized_title

    filter_conditions: dict[str, Any] = {
        f"experiences.{experience_uuid}": {"$exists": True},
        f"experiences.{experience_uuid}.skill_linking_status": {"$ne": "LINKED"},
    }
    if started_at is not None:
        filter_conditions[f"experiences.{experience_uuid}.linking_started_at"] = {"$eq": started_at}
    if expected_input_version is not None:
        filter_conditions[f"experiences.{experience_uuid}.linking_input_version"] = _counter_filter(
            expected_input_version
        )

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        filter_conditions=filter_conditions,
    )


def user_edits_update(experience_uuid: str,
                      user_edits: dict[str, Any],
                      *,
                      updated_at: datetime | None = None) -> StateUpdate:
    """
    Build a :class:`StateUpdate` storing the person's edits of one experience, replacing the ones stored before.

    Does nothing for an experience that is no longer recorded. Leaves ``turn_revision`` alone, so an edit never
    makes a turn that is running at the same time fail, and that turn does not overwrite the edit either.
    """
    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields={
            f"experiences.{experience_uuid}.user_edits": user_edits,
            "updated_at": updated_at or truncate_microseconds(get_now()),
        },
        filter_conditions={f"experiences.{experience_uuid}": {"$exists": True}},
    )


def linked_skills_explore_state_updates(entity: ExperienceEntity,
                                        *,
                                        editable: ExperienceEntity[tuple[int, SkillEntity]]) -> list[StateUpdate]:
    """
    Build targeted :class:`StateUpdate` operations persisting a newly background-linked experience into
    ``explore_experiences_director_state`` without overwriting concurrent edits or other experiences.

    1. Updates ``experiences_state.<uuid>`` to ``PROCESSED`` with the linked skills (and normalized title).
    2. Atomically ``$push``es the editable copy onto ``explored_experiences`` only when the experience is
       present in ``experiences_state``, ``explored_experiences`` is not ``None``, and the uuid is neither
       already in ``explored_experiences`` nor in ``deleted_experiences``.

    :param entity: The linked experience as the conversation recorded it.
    :param editable: The same experience as the person sees it, with their edits.
    """
    state_prefix = f"experiences_state.{entity.uuid}"
    set_fields: dict[str, Any] = {
        f"{state_prefix}.dive_in_phase": DiveInPhase.PROCESSED.name,
        f"{state_prefix}.experience.top_skills": [skill.model_dump() for skill in entity.top_skills],
        f"{state_prefix}.experience.remaining_skills": [skill.model_dump() for skill in entity.remaining_skills],
    }
    if entity.normalized_experience_title:
        set_fields[f"{state_prefix}.experience.normalized_experience_title"] = entity.normalized_experience_title

    update_experience_state = StateUpdate(
        collection=Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
        set_fields=set_fields,
        filter_conditions={state_prefix: {"$exists": True}},
    )

    push_explored_experience = StateUpdate(
        collection=Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
        push_fields={"explored_experiences": editable.model_dump()},
        filter_conditions={
            state_prefix: {"$exists": True},
            "explored_experiences": {"$ne": None},
            "explored_experiences.uuid": {"$ne": entity.uuid},
            "deleted_experiences.uuid": {"$ne": entity.uuid},
        },
    )

    return [update_experience_state, push_explored_experience]
