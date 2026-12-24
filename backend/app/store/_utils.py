from datetime import datetime
from typing import Any, Callable

from app.agent.experience import ExperienceEntity
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import DiveInPhase
from app.application_state import ApplicationState, StateUpdate
from app.conversation_flows.state import ConversationFlowState
from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity
from common_libs.time_utilities import mongo_date_to_datetime

INSERT_ONLY_STATE_PARTS: frozenset[str] = frozenset({Collections.CONVERSATION_FLOW_STATE})


def serialize_state_part(part: Any) -> dict[str, Any]:
    """Serialize a state part for persistence, preferring ``to_document()`` over ``model_dump()``."""
    if hasattr(part, "to_document"):
        return part.to_document()
    return part.model_dump()


def deserialize_state_part(part_type: type[Any], doc: dict[str, Any]) -> Any:
    """Deserialize a persisted state part, preferring ``from_document()`` over ``model_validate()``."""
    if hasattr(part_type, "from_document"):
        return part_type.from_document(doc)
    return part_type.model_validate(doc)


def normalize_state_doc(collection: str, doc: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a persisted state part document to its current on-disk shape when needed."""
    if collection == Collections.CONVERSATION_FLOW_STATE and ConversationFlowState.needs_document_upgrade(doc):
        return ConversationFlowState.from_document(doc).to_document()
    return doc


def filter_explored_experiences(state: ApplicationState) -> list[ExperienceEntity[tuple[int, SkillEntity]]]:
    """
    Populate explored_experiences based on experiences_state
    where dive_in_phase == DiveInPhase.PROCESSED
    """
    return [
        get_editable_experience(exp_state.experience)
        for exp_state in state.explore_experiences_director_state.experiences_state.values()
        if exp_state.dive_in_phase == DiveInPhase.PROCESSED
    ]


class _ArrayFieldValues:
    """Values collected when traversing a dot-path across a list, tracking elements missing the path."""

    def __init__(self, values: list[Any], *, has_missing: bool) -> None:
        self.values = values
        self.has_missing = has_missing


def _resolve_dot_path_parts(current: Any, parts: list[str]) -> tuple[bool, Any]:
    """
    Resolve dot-path ``parts`` against ``current``, returning ``(exists, value)``.

    When an intermediate value is a ``list``, resolves the remaining path against every element and
    wraps collected values in :class:`_ArrayFieldValues` to mirror MongoDB array-element dot-path filtering.
    """
    for idx, part in enumerate(parts):
        if isinstance(current, dict):
            if part in current:
                current = current[part]
                continue
            return False, None
        if isinstance(current, list):
            remaining = parts[idx:]
            matched_values: list[Any] = []
            has_missing = False
            for item in current:
                if not isinstance(item, dict):
                    has_missing = True
                    continue
                exists, value = _resolve_dot_path_parts(item, remaining)
                if not exists:
                    has_missing = True
                    continue
                if isinstance(value, _ArrayFieldValues):
                    matched_values.extend(value.values)
                    has_missing = has_missing or value.has_missing
                else:
                    matched_values.append(value)
            return bool(matched_values), _ArrayFieldValues(matched_values, has_missing=has_missing)
        return False, None
    return True, current


def _resolve_dot_path(doc: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Resolve a MongoDB-style dot-path against ``doc``, returning ``(exists, value)``."""
    return _resolve_dot_path_parts(doc, path.split("."))


def _coerce_comparable(value: Any, expected: Any) -> Any:
    """Coerce JSON-serialized ISO timestamps or naive MongoDB datetimes to match ``expected``."""
    if isinstance(expected, datetime):
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value)
            except ValueError:
                return None
        if isinstance(value, datetime) and value.tzinfo is None and expected.tzinfo is not None:
            return mongo_date_to_datetime(value)
    return value


def _matches_lt(exists: bool, value: Any, expected: Any) -> bool:
    """Evaluate MongoDB ``$lt`` against a resolved dot-path value."""
    if not exists or value is None or expected is None:
        return False
    lhs = _coerce_comparable(value, expected)
    if lhs is None:
        return False
    try:
        return bool(lhs < expected)
    except TypeError:
        return False


def _matches_array_operator(exists: bool,
                            array_values: _ArrayFieldValues,
                            operator: str,
                            expected: Any) -> bool:
    """Evaluate a MongoDB field operator against values gathered across an array dot-path."""
    if operator == "$exists":
        return exists == bool(expected)
    if operator == "$eq":
        if expected is None:
            return not exists or array_values.has_missing or any(item is None for item in array_values.values)
        return any(_matches_operator(True, item, "$eq", expected) for item in array_values.values)
    if operator == "$ne":
        return not _matches_array_operator(exists, array_values, "$eq", expected)
    if operator == "$in":
        return any(_matches_array_operator(exists, array_values, "$eq", item) for item in expected)
    if operator == "$lt":
        return any(_matches_lt(True, item, expected) for item in array_values.values)
    raise NotImplementedError(f"Unsupported filter operator in StateUpdate: {operator!r}")


def _matches_operator(exists: bool, value: Any, operator: str, expected: Any) -> bool:
    """Evaluate a single MongoDB field operator against a resolved dot-path value."""
    if isinstance(value, _ArrayFieldValues):
        return _matches_array_operator(exists, value, operator, expected)
    if operator == "$exists":
        return exists == bool(expected)
    if operator == "$eq":
        return (not exists or value is None) if expected is None else (
            exists and _coerce_comparable(value, expected) == expected
        )
    if operator == "$ne":
        return not _matches_operator(exists, value, "$eq", expected)
    if operator == "$in":
        return any(_matches_operator(exists, value, "$eq", item) for item in expected)
    if operator == "$lt":
        return _matches_lt(exists, value, expected)
    raise NotImplementedError(f"Unsupported filter operator in StateUpdate: {operator!r}")


def matches_filter_conditions(doc: dict[str, Any], filter_conditions: dict[str, Any]) -> bool:
    """
    Evaluate MongoDB-style ``filter_conditions`` against a dict document.

    Supports ``$or``, ``$exists``, ``$eq``, ``$ne``, ``$in`` (where ``None`` matches a missing field),
    ``$lt``, array-element dot-path traversal, and direct value equality. Raises ``NotImplementedError``
    for unsupported MongoDB operators so unknown filters never silently pass.
    """
    for path, condition in filter_conditions.items():
        if path == "$or":
            if not isinstance(condition, list) or not any(
                matches_filter_conditions(doc, sub_filter) for sub_filter in condition
            ):
                return False
            continue
        exists, value = _resolve_dot_path(doc, path)
        if isinstance(condition, dict):
            if not all(_matches_operator(exists, value, op, exp) for op, exp in condition.items()):
                return False
        elif not _matches_operator(exists, value, "$eq", condition):
            return False
    return True


def apply_dot_path_set(doc: dict[str, Any], path: str, value: Any) -> None:
    """Set a nested value in ``doc`` using a MongoDB-style dot-path, creating intermediate dicts."""
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        if part not in current or not isinstance(current[part], dict):
            current[part] = {}
        current = current[part]
    current[parts[-1]] = value


def apply_dot_path_unset(doc: dict[str, Any], path: str) -> None:
    """Remove a nested key from ``doc`` using a MongoDB-style dot-path if present."""
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        if not isinstance(current, dict) or part not in current:
            return
        current = current[part]
    if isinstance(current, dict):
        current.pop(parts[-1], None)


def apply_dot_path_push(doc: dict[str, Any], path: str, value: Any) -> None:
    """Append ``value`` to a nested list in ``doc`` using a MongoDB-style dot-path, creating it if absent."""
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        if part not in current or not isinstance(current[part], dict):
            current[part] = {}
        current = current[part]
    leaf = parts[-1]
    if leaf not in current:
        current[leaf] = [value]
        return
    target = current[leaf]
    if isinstance(target, list):
        target.append(value)
        return
    raise TypeError(f"Cannot $push to non-list field at path {path!r}")


def apply_state_update_to_dict(doc: dict[str, Any],
                               update: StateUpdate,
                               *,
                               serialize_value: Callable[[Any], Any] | None = None) -> bool:
    """
    Apply a :class:`StateUpdate` to a dict document in place.

    Returns ``True`` if the filter conditions matched and updates were applied, ``False`` otherwise.
    """
    if not update.set_fields and not update.unset_fields and not update.push_fields:
        return False
    if not matches_filter_conditions(doc, update.filter_conditions):
        return False
    for path, value in update.set_fields.items():
        apply_dot_path_set(doc, path, serialize_value(value) if serialize_value is not None else value)
    for path in update.unset_fields:
        apply_dot_path_unset(doc, path)
    for path, value in update.push_fields.items():
        apply_dot_path_push(doc, path, serialize_value(value) if serialize_value is not None else value)
    return True
