"""
Checks that need more than one spec at once. Single-spec invariants live on the models in ``schemas.py``.
"""
from app.conversation_flows.config.schemas import (
    UNKNOWN_EXPERIENCE_TYPE,
    ExperienceTypesConfig,
    FlowConfig,
    FlowSpecError,
)


def validate_flow_against_experience_types(flow: FlowConfig, types: ExperienceTypesConfig) -> None:
    """
    Check that every experience type a flow refers to exists in the experience types it uses.

    :raises FlowSpecError: when ``flow.experience_types`` is not ``types.id``, or when a
        ``topics[].covers`` or ``depth.priority_types`` ID is not declared in ``types`` or is ``UNKNOWN``.
    """
    if flow.experience_types != types.id:
        raise FlowSpecError(
            f"flow '{flow.id}' uses experience types '{flow.experience_types}', but was checked against '{types.id}'")

    declared = set(types.type_ids)
    problems: list[str] = []

    for topic in flow.topics:
        problems.extend(
            f"topics[{topic.id}].covers: {_describe(type_id)}"
            for type_id in topic.covers
            if type_id == UNKNOWN_EXPERIENCE_TYPE or type_id not in declared)

    if flow.depth is not None:
        problems.extend(
            f"depth.priority_types: {_describe(type_id)}"
            for type_id in flow.depth.priority_types or ()
            if type_id == UNKNOWN_EXPERIENCE_TYPE or type_id not in declared)

    if problems:
        raise FlowSpecError(
            f"flow '{flow.id}' does not match experience types '{types.id}' "
            f"(declared: {sorted(declared)}): " + "; ".join(problems))


def _describe(type_id: str) -> str:
    if type_id == UNKNOWN_EXPERIENCE_TYPE:
        return f"'{UNKNOWN_EXPERIENCE_TYPE}' is reserved and cannot be referenced"
    return f"'{type_id}' is not declared"
