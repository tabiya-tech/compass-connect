import logging
from typing import AsyncIterator

from app.application_state import ApplicationStateStore, ApplicationState, StateUpdate
from app.conversation_flows.state import ConversationFlowState
from app.server_dependencies.database_collections import Collections
from app.store.json_application_state_store import (
    apply_dot_path_set,
    apply_dot_path_unset,
    matches_filter_conditions,
)


class InMemoryApplicationStateStore(ApplicationStateStore):
    """
    An im-memory store for application state
    """

    async def get_all_session_ids(self) -> AsyncIterator[int]:
        raise NotImplementedError("Not implemented yet")

    def __init__(self):
        self._store: dict[int, ApplicationState] = {}
        self._logger = logging.getLogger(self.__class__.__name__)

    async def get_state(self, session_id: int) -> ApplicationState:
        """
        Get the application state for a session.
        """
        return self._store.get(session_id)

    async def save_state(self, state: ApplicationState):
        """
        Save the application state for a session
        """
        self._store[state.session_id] = state

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> None:
        """Apply targeted partial updates to an in-memory session state."""
        state = self._store.get(session_id)
        if state is None:
            return
        for update in updates:
            if update.collection == Collections.CONVERSATION_FLOW_STATE and state.conversation_flow_state is not None:
                doc = state.conversation_flow_state.to_document()
                if not matches_filter_conditions(doc, update.filter_conditions):
                    continue
                for path, value in update.set_fields.items():
                    apply_dot_path_set(doc, path, value)
                for path in update.unset_fields:
                    apply_dot_path_unset(doc, path)
                state.conversation_flow_state = ConversationFlowState.from_document(doc)

    async def delete_state(self, session_id: int) -> None:
        """
        Delete the application state for a session
        """
        if session_id in self._store:
            del self._store[session_id]
        else:
            self._logger.info("Session ID %s not found.", session_id)
