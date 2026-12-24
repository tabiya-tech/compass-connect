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
from app.application_state import ApplicationState, ApplicationStateStore, StateUpdate
from app.conversation_flows.state import ConversationFlowState
from app.conversation_memory.conversation_memory_types import ConversationMemoryManagerState


def matches_filter_conditions(doc: dict[str, Any], filter_conditions: dict[str, Any]) -> bool:
    for path, condition in filter_conditions.items():
        if isinstance(condition, dict) and "$exists" in condition:
            current: Any = doc
            exists = True
            for part in path.split("."):
                if isinstance(current, dict) and part in current:
                    current = current[part]
                else:
                    exists = False
                    break
            if exists != bool(condition["$exists"]):
                return False
    return True


def apply_dot_path_set(doc: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        if part not in current or not isinstance(current[part], dict):
            current[part] = {}
        current = current[part]
    current[parts[-1]] = value


def apply_dot_path_unset(doc: dict[str, Any], path: str) -> None:
    parts = path.split(".")
    current = doc
    for part in parts[:-1]:
        if not isinstance(current, dict) or part not in current:
            return
        current = current[part]
    if isinstance(current, dict):
        current.pop(parts[-1], None)


class JSONApplicationStateStore(ApplicationStateStore):
    """
    A store that saves application states to individual JSON files.
    Each session is stored in a separate file named export-{session_id}.json.
    """

    def __init__(self, directory_path: str):
        """
        Initialize the JSON application state store.
        :param directory_path: The directory where JSON files will be stored
        """
        self._directory_path = directory_path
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
        self._logger.debug(f"Reading state for session id {session_id} from JSON file: {file_path}")

        if not os.path.exists(file_path):
            self._logger.warning(f"State file for session {session_id} does not exist: {file_path}")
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
            self._logger.error(f"Error reading state file for session {session_id}: {e}")
            return None

    async def save_state(self, state: ApplicationState):
        """
        Save a state to a JSON file.
        Legacy collections overwrite in full; ``conversation_flow_state`` is only written when absent
        (matching ``DatabaseApplicationStateStore``'s ``$setOnInsert`` semantics).
        :param state: The state to save
        """
        file_path = self._get_file_path(state.session_id)
        state_dict = json.loads(state.model_dump_json())
        if state.conversation_flow_state is not None:
            existing_flow = None
            if os.path.exists(file_path):
                with open(file_path, 'r', encoding='utf-8') as f:
                    existing_flow = json.load(f).get("conversation_flow_state")
            if existing_flow is not None:
                state_dict["conversation_flow_state"] = existing_flow
            else:
                state_dict["conversation_flow_state"] = json.loads(
                    json.dumps(state.conversation_flow_state.to_document(), default=str)
                )

        try:
            self._logger.debug(f"Saving state for session id {state.session_id} to JSON file: {file_path}")
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(state_dict, f, indent=2)
        except Exception as e:
            self._logger.error(f"Error saving state for session {state.session_id}: {e}")
            raise

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> None:
        """Apply targeted partial updates to a session's JSON state file."""
        if not updates:
            return
        file_path = self._get_file_path(session_id)
        if not os.path.exists(file_path):
            return
        with open(file_path, 'r', encoding='utf-8') as f:
            state_dict = json.load(f)

        for update in updates:
            if update.collection == "session_id" or update.collection not in ApplicationState.model_fields:
                raise ValueError(f"Unknown state collection: {update.collection!r}")
            target_doc = state_dict.get(update.collection)
            if not isinstance(target_doc, dict):
                continue
            if not matches_filter_conditions(target_doc, update.filter_conditions):
                continue
            for path, value in update.set_fields.items():
                apply_dot_path_set(target_doc, path, json.loads(json.dumps(value, default=str)))
            for path in update.unset_fields:
                apply_dot_path_unset(target_doc, path)

        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(state_dict, f, indent=2)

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
        except Exception as e:
            self._logger.error(f"Error deleting state file for session {session_id}: {e}")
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
            except Exception as e:
                self._logger.error(f"Error parsing session ID from file {file_path}: {e}")
                continue
