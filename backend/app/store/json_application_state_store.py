import json
import logging
import os
from pathlib import Path
from typing import Any, Optional, AsyncGenerator

from app.agent.agent_director.abstract_agent_director import AgentDirectorState
from app.agent.collect_experiences_agent import CollectExperiencesAgentState
from app.agent.explore_experiences_agent_director import ExploreExperiencesAgentDirectorState
from app.agent.skill_explorer_agent import SkillsExplorerAgentState
from app.agent.welcome_agent import WelcomeAgentState
from app.agent.preference_elicitation_agent import PreferenceElicitationAgentState
from app.agent.recommender_advisor_agent import RecommenderAdvisorAgentState
from app.application_state import ApplicationState, ApplicationStateStore, StateConflictError, StateUpdate
from app.conversation_flows.state import ConversationFlowState
from app.conversation_memory.conversation_memory_types import ConversationMemoryManagerState
from app.store._utils import (
    INSERT_ONLY_STATE_PARTS,
    apply_state_update_to_dict,
    normalize_state_doc,
    serialize_state_part,
)


def _json_safe(value):
    return json.loads(json.dumps(value, default=str))


class JSONApplicationStateStore(ApplicationStateStore):
    """
    A store that saves application states to individual JSON files.
    Each session is stored in a separate file named export-{session_id}.json.
    """

    def __init__(self, directory_path: str, overwrite_insert_only: bool = False):
        """
        Initialize the JSON application state store.
        :param directory_path: The directory where JSON files will be stored
        :param overwrite_insert_only: If True, save_state() overwrites insert-only state parts
            instead of preserving existing values (useful for full-snapshot exports).
        """
        self._directory_path = directory_path
        self._overwrite_insert_only = overwrite_insert_only
        os.makedirs(self._directory_path, exist_ok=True)
        self._logger = logging.getLogger(self.__class__.__name__)

    def _get_file_path(self, session_id: int) -> str:
        """Get the file path for a session ID"""
        session_id_path = os.path.join(self._directory_path, str(session_id))
        os.makedirs(session_id_path, exist_ok=True)
        return os.path.join(session_id_path, "state.json")

    async def get_state(self, session_id: int) -> Optional[ApplicationState]:
        """
        Get a state by session ID.
        :param session_id: The session ID
        :return: The state, or None if not found
        """
        file_path = self._get_file_path(session_id)
        self._logger.debug("Reading state for session id %s from JSON file: %s", session_id, file_path)

        if not os.path.exists(file_path):
            self._logger.warning("State file for session %s does not exist: %s", session_id, file_path)
            return None

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                state_dict = json.load(f)
                return ApplicationState(
                    session_id=session_id,
                    agent_director_state=AgentDirectorState.from_document(state_dict['agent_director_state']),
                    welcome_agent_state=WelcomeAgentState.from_document(state_dict['welcome_agent_state']),
                    explore_experiences_director_state=ExploreExperiencesAgentDirectorState.from_document(
                        state_dict['explore_experiences_director_state']),
                    conversation_memory_manager_state=ConversationMemoryManagerState.from_document(
                        state_dict['conversation_memory_manager_state']),
                    collect_experience_state=CollectExperiencesAgentState.from_document(
                        state_dict['collect_experience_state']),
                    skills_explorer_agent_state=SkillsExplorerAgentState.from_document(
                        state_dict['skills_explorer_agent_state']),
                    preference_elicitation_agent_state=PreferenceElicitationAgentState.from_document(
                        state_dict['preference_elicitation_agent_state']),
                    recommender_advisor_agent_state=RecommenderAdvisorAgentState.from_document(
                        state_dict['recommender_advisor_agent_state']
                    ) if 'recommender_advisor_agent_state' in state_dict
                    else RecommenderAdvisorAgentState(session_id=session_id),
                    # Absent for legacy sessions, which is every session that does not run a conversation flow.
                    conversation_flow_state=ConversationFlowState.from_document(
                        state_dict['conversation_flow_state']
                    ) if state_dict.get('conversation_flow_state') else None
                )
        except (json.JSONDecodeError, FileNotFoundError) as e:
            self._logger.error("Error reading state file for session %s: %s", session_id, e)
            return None

    async def save_state(self, state: ApplicationState):
        """
        Save a state to a JSON file.
        Insert-only state parts are preserved from the existing file when present (matching
        ``DatabaseApplicationStateStore``'s ``$setOnInsert`` semantics) unless
        ``overwrite_insert_only`` is True; all other parts overwrite in full.
        :param state: The state to save
        """
        file_path = self._get_file_path(state.session_id)
        existing_dict: dict[str, Any] = {}
        if not self._overwrite_insert_only and os.path.exists(file_path):
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    existing_dict = json.load(f)
            except json.JSONDecodeError as e:
                self._logger.warning(
                    "Existing state file for session %s is corrupt (%s); overwriting with new snapshot",
                    state.session_id,
                    e,
                )
                existing_dict = {}

        state_dict: dict[str, Any] = {"session_id": state.session_id}
        for field_name in ApplicationState.model_fields:
            if field_name == "session_id":
                continue
            part = getattr(state, field_name)
            if field_name in INSERT_ONLY_STATE_PARTS and existing_dict.get(field_name) is not None:
                state_dict[field_name] = existing_dict[field_name]
            elif part is None:
                state_dict[field_name] = None
            else:
                state_dict[field_name] = _json_safe(serialize_state_part(part))

        try:
            self._logger.debug("Saving state for session id %s to JSON file: %s", state.session_id, file_path)
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(state_dict, f, indent=2)
        except Exception as e:
            self._logger.error("Error saving state for session %s: %s", state.session_id, e)
            raise

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        """Apply targeted partial updates to a session's JSON state file."""
        if not updates:
            return []
        file_path = self._get_file_path(session_id)
        if not os.path.exists(file_path):
            for update in updates:
                if update.require_match:
                    raise StateConflictError(session_id, update.collection)
            return [False] * len(updates)
        with open(file_path, 'r', encoding='utf-8') as f:
            state_dict = json.load(f)

        results: list[bool] = []
        for update in updates:
            if update.collection == "session_id" or update.collection not in ApplicationState.model_fields:
                raise ValueError(f"Unknown state collection: {update.collection!r}")
            target_doc = state_dict.get(update.collection)
            if not isinstance(target_doc, dict):
                if update.require_match:
                    raise StateConflictError(session_id, update.collection)
                results.append(False)
                continue
            normalized_doc = normalize_state_doc(update.collection, target_doc)
            if normalized_doc is not target_doc:
                target_doc = _json_safe(normalized_doc)
                state_dict[update.collection] = target_doc
            applied = apply_state_update_to_dict(target_doc, update, serialize_value=_json_safe)
            if not applied and update.require_match:
                raise StateConflictError(session_id, update.collection)
            results.append(applied)

        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(state_dict, f, indent=2)
        return results

    async def delete_state(self, session_id: int) -> bool:
        """
        Delete a state file.
        
        Args:
            session_id: The session ID of the state to delete
            
        Returns:
            True if the state was deleted, False if it didn't exist
        """
        file_path = self._get_file_path(session_id)
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
                return True
            return False
        except OSError as e:
            self._logger.error("Error deleting state file for session %s: %s", session_id, e)
            return False

    async def get_all_session_ids(self) -> AsyncGenerator[int, None]:
        """
        Get all session IDs from the JSON files in the directory.

        :return: An async generator that yields session IDs
        """
        directory = Path(self._directory_path)
        for file_path in directory.iterdir():
            try:
                # Extract session ID from filename
                filename = os.path.basename(file_path)
                session_id = int(filename)
                yield session_id
            except ValueError as e:
                self._logger.error("Error parsing session ID from file %s: %s", file_path, e)
                continue
