"""
Pure builders for targeted MongoDB updates to ``conversation_flow_state``.

Instead of overwriting the entire :class:`~app.conversation_flows.state.ConversationFlowState` document on
every turn, turns diff ``state_before`` against ``state_after`` and emit only changed paths, while
background skill linking emits an atomic ``$set`` on the linked experience's skill fields only.
"""
from datetime import datetime
from typing import Any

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

    for exp_uuid in before_exps:
        if exp_uuid not in after_exps:
            unset_fields.append(f"experiences.{exp_uuid}")

    if not set_fields and not unset_fields:
        return None

    set_fields["turn_revision"] = before.turn_revision + 1
    set_fields["updated_at"] = updated_at or truncate_microseconds(get_now())

    # A document saved before the revision existed has none, which None matches.
    expected_revisions = [0, None] if before.turn_revision == 0 else [before.turn_revision]

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        unset_fields=unset_fields,
        filter_conditions={"turn_revision": {"$in": expected_revisions}},
        require_match=True,
    )


def claim_skill_linking_update(experience_uuid: str,
                               *,
                               started_at: datetime,
                               stale_before: datetime) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` claiming the background skill-linking lease for one experience.

    Only matches when the experience exists, is not yet ``LINKED``, and has no active lease (missing,
    ``None``, or older than ``stale_before``).
    """
    lease_field = f"experiences.{experience_uuid}.linking_started_at"
    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields={
            lease_field: started_at,
            "updated_at": started_at,
        },
        filter_conditions={
            f"experiences.{experience_uuid}": {"$exists": True},
            f"experiences.{experience_uuid}.skill_linking_status": {"$ne": "LINKED"},
            "$or": [
                {lease_field: {"$exists": False}},
                {lease_field: {"$eq": None}},
                {lease_field: {"$lt": stale_before}},
            ],
        },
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


def linked_skills_update(experience_uuid: str,
                         *,
                         top_skills: list[SkillEntity],
                         remaining_skills: list[SkillEntity],
                         normalized_title: str | None,
                         updated_at: datetime | None = None) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` writing background-linked skills for one experience.

    Guarded by ``experiences.<uuid>: {$exists: True}`` and ``experiences.<uuid>.skill_linking_status: {$ne: "LINKED"}``
    so a late result for an experience that was merged away, belongs to a reset session, or was already linked
    (e.g. by a closing turn) is a safe no-op.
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

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        filter_conditions={
            f"experiences.{experience_uuid}": {"$exists": True},
            f"experiences.{experience_uuid}.skill_linking_status": {"$ne": "LINKED"},
        },
    )
