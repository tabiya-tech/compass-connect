"""
Pure builders for targeted MongoDB updates to ``conversation_flow_state``.

Instead of overwriting the entire :class:`~app.conversation_flows.state.ConversationFlowState` document on
every turn, turns diff ``state_before`` against ``state_after`` and emit only changed paths, while
background skill linking emits an atomic ``$set`` on the linked experience's skill fields only.
"""
from datetime import datetime
from typing import Any

from app.application_state import StateUpdate
from app.conversation_flows.state import ConversationFlowExperience, ConversationFlowState, utc_now
from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity

_TOP_LEVEL_DIFF_FIELDS = (
    "pinned",
    "turn_tracking",
    "topic_coverage",
    "experience_id_counter",
    "finished",
    "finish_reason",
)

_EXPERIENCE_FIELDS = tuple(ConversationFlowExperience.model_fields.keys())


def diff_flow_state(before: ConversationFlowState,
                    after: ConversationFlowState,
                    *,
                    updated_at: datetime | None = None) -> StateUpdate | None:
    """
    Compute the minimal :class:`StateUpdate` to move ``before`` to ``after`` in ``conversation_flow_state``.

    Never emits ``session_id`` or ``created_at``. Only emits ``experiences.<uuid>.<field>`` for fields that
    actually changed, so skill fields written concurrently by background linking are never overwritten by a
    turn that did not touch them. Returns ``None`` when nothing changed.
    """
    before_dump = before.model_dump()
    after_dump = after.model_dump()

    set_fields: dict[str, Any] = {}
    unset_fields: list[str] = []

    for field in _TOP_LEVEL_DIFF_FIELDS:
        if before_dump[field] != after_dump[field]:
            set_fields[field] = after_dump[field]

    before_exps = {exp.uuid: exp.model_dump() for exp in before.experiences}
    after_exps = {exp.uuid: exp.model_dump() for exp in after.experiences}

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

    now = updated_at or utc_now()
    after.updated_at = now
    set_fields["updated_at"] = now

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        unset_fields=unset_fields,
    )


def linked_skills_update(experience_uuid: str,
                         *,
                         top_skills: list[SkillEntity],
                         remaining_skills: list[SkillEntity],
                         normalized_title: str | None,
                         updated_at: datetime | None = None) -> StateUpdate:
    """
    Build an atomic :class:`StateUpdate` writing background-linked skills for one experience.

    Guarded by ``experiences.<uuid>: {$exists: True}`` so a late result for an experience that was merged
    away or belongs to a reset session is a safe no-op.
    """
    set_fields: dict[str, Any] = {
        f"experiences.{experience_uuid}.top_skills": [skill.model_dump() for skill in top_skills],
        f"experiences.{experience_uuid}.remaining_skills": [skill.model_dump() for skill in remaining_skills],
        f"experiences.{experience_uuid}.skills_linked": True,
        "updated_at": updated_at or utc_now(),
    }
    if normalized_title:
        set_fields[f"experiences.{experience_uuid}.normalized_title"] = normalized_title

    return StateUpdate(
        collection=Collections.CONVERSATION_FLOW_STATE,
        set_fields=set_fields,
        filter_conditions={f"experiences.{experience_uuid}": {"$exists": True}},
    )
