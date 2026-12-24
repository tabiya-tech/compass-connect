import logging
from typing import AsyncIterator

from app.application_state import ApplicationStateStore, ApplicationState, StateConflictError, StateUpdate
from app.store._utils import (
    INSERT_ONLY_STATE_PARTS,
    apply_state_update_to_dict,
    deserialize_state_part,
    serialize_state_part,
)


class InMemoryApplicationStateStore(ApplicationStateStore):
    """
    An in-memory store for application state.
    """

    async def get_all_session_ids(self) -> AsyncIterator[int]:
        raise NotImplementedError("Not implemented yet")

    def __init__(self):
        self._store: dict[int, ApplicationState] = {}
        self._logger = logging.getLogger(self.__class__.__name__)

    async def get_state(self, session_id: int) -> ApplicationState | None:
        """
        Get the application state for a session.
        """
        state = self._store.get(session_id)
        return state.model_copy(deep=True) if state is not None else None

    async def save_state(self, state: ApplicationState):
        """
        Save the application state for a session.
        Insert-only state parts are preserved when already present (matching
        ``DatabaseApplicationStateStore``'s ``$setOnInsert`` semantics); all other parts overwrite in full.
        """
        existing = self._store.get(state.session_id)
        stored = state.model_copy(deep=True)
        if existing is not None:
            for part_name in INSERT_ONLY_STATE_PARTS:
                existing_part = getattr(existing, part_name, None)
                if existing_part is not None:
                    setattr(stored, part_name, existing_part.model_copy(deep=True))
        self._store[state.session_id] = stored

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        """Apply targeted partial updates to an in-memory session state."""
        if not updates:
            return []
        state = self._store.get(session_id)
        if state is None:
            for update in updates:
                if update.require_match:
                    raise StateConflictError(session_id, update.collection)
            return [False] * len(updates)
        results: list[bool] = []
        for update in updates:
            if update.collection == "session_id" or update.collection not in ApplicationState.model_fields:
                raise ValueError(f"Unknown state collection: {update.collection!r}")
            part = getattr(state, update.collection)
            if part is None:
                if update.require_match:
                    raise StateConflictError(session_id, update.collection)
                results.append(False)
                continue
            doc = serialize_state_part(part)
            matched = apply_state_update_to_dict(doc, update)
            if matched:
                setattr(state, update.collection, deserialize_state_part(type(part), doc))
            elif update.require_match:
                raise StateConflictError(session_id, update.collection)
            results.append(matched)
        return results

    async def delete_state(self, session_id: int) -> None:
        """
        Delete the application state for a session
        """
        if session_id in self._store:
            del self._store[session_id]
        else:
            self._logger.info("Session ID %s not found.", session_id)
