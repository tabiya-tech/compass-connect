import logging
from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Optional

from pydantic import BaseModel, Field

from app.agent.agent_director.abstract_agent_director import AgentDirectorState
from app.agent.collect_experiences_agent import CollectExperiencesAgentState
from app.agent.explore_experiences_agent_director import ExploreExperiencesAgentDirectorState
from app.agent.skill_explorer_agent import SkillsExplorerAgentState
from app.agent.welcome_agent import WelcomeAgentState
from app.agent.preference_elicitation_agent import PreferenceElicitationAgentState
from app.agent.recommender_advisor_agent import RecommenderAdvisorAgentState
from app.app_config import DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
from app.conversation_flows.config.loader import load_flow_bundle
from app.conversation_flows.flow_selector import IConversationFlowSelector
from app.conversation_flows.state import ConversationFlowState
from app.conversation_memory.conversation_memory_types import ConversationMemoryManagerState
from app.countries import Country


class ApplicationState(BaseModel):
    """
    The application state.
    This is an aggregation of the states of the different components of the application.
    """
    session_id: int
    agent_director_state: AgentDirectorState
    welcome_agent_state: WelcomeAgentState
    explore_experiences_director_state: ExploreExperiencesAgentDirectorState
    conversation_memory_manager_state: ConversationMemoryManagerState
    collect_experience_state: CollectExperiencesAgentState
    skills_explorer_agent_state: SkillsExplorerAgentState
    preference_elicitation_agent_state: PreferenceElicitationAgentState
    recommender_advisor_agent_state: RecommenderAdvisorAgentState
    conversation_flow_state: Optional[ConversationFlowState] = None
    """
    The state of the conversation flow runner, for sessions that run one. None for legacy sessions,
    which is every session unless a flow is configured. See `app/conversation_flows/`.
    """

    def __init__(self, *,
                 session_id: int,
                 agent_director_state: AgentDirectorState,
                 welcome_agent_state: WelcomeAgentState,
                 explore_experiences_director_state: ExploreExperiencesAgentDirectorState,
                 conversation_memory_manager_state: ConversationMemoryManagerState,
                 collect_experience_state: CollectExperiencesAgentState,
                 skills_explorer_agent_state: SkillsExplorerAgentState,
                 preference_elicitation_agent_state: PreferenceElicitationAgentState,
                 recommender_advisor_agent_state: RecommenderAdvisorAgentState,
                 conversation_flow_state: Optional[ConversationFlowState] = None):
        if session_id != agent_director_state.session_id:
            raise ValueError("Session ID mismatch in Agent Director State")
        if session_id != welcome_agent_state.session_id:
            raise ValueError("Session ID mismatch in Welcome Agent State")
        if session_id != explore_experiences_director_state.session_id:
            raise ValueError("Session ID mismatch in Explore Experiences Director State")
        if session_id != conversation_memory_manager_state.session_id:
            raise ValueError("Session ID mismatch in Conversation Memory Manager State")
        if session_id != collect_experience_state.session_id:
            raise ValueError("Session ID mismatch in Collect Experience State")
        if session_id != skills_explorer_agent_state.session_id:
            raise ValueError("Session ID mismatch in Skills Explorer Agent State")
        if session_id != preference_elicitation_agent_state.session_id:
            raise ValueError("Session ID mismatch in Preference Elicitation Agent State")
        if session_id != recommender_advisor_agent_state.session_id:
            raise ValueError("Session ID mismatch in Recommender Advisor Agent State")
        if conversation_flow_state is not None and session_id != conversation_flow_state.session_id:
            raise ValueError("Session ID mismatch in Conversation Flow State")

        super().__init__(session_id=session_id,
                         agent_director_state=agent_director_state,
                         welcome_agent_state=welcome_agent_state,
                         explore_experiences_director_state=explore_experiences_director_state,
                         conversation_memory_manager_state=conversation_memory_manager_state,
                         collect_experience_state=collect_experience_state,
                         skills_explorer_agent_state=skills_explorer_agent_state,
                         preference_elicitation_agent_state=preference_elicitation_agent_state,
                         recommender_advisor_agent_state=recommender_advisor_agent_state,
                         conversation_flow_state=conversation_flow_state
                         )

    @classmethod
    def new_state(cls,
                  session_id: int,
                  country_of_user: Country = None,
                  conversation_flow_id: Optional[str] = None,
                  conversation_flow_region_context_id: str = DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
                  ) -> "ApplicationState":
        """
        Create a new application state for the given session ID.
        All the states are initialized with the session ID and their default values.
        :param session_id:
        :param country_of_user: The country of the user
        :param conversation_flow_id: The conversation flow the session runs, or None for the legacy flow.
            When set, it is pinned on the agent director state and the conversation flow state is created from its specs.
        :param conversation_flow_region_context_id: The region context the conversation flow runs with.
        :raises FlowSpecError: when conversation_flow_id or conversation_flow_region_context_id names
            a spec that does not exist or is invalid.
        """
        if country_of_user is None:
            country_of_user = Country.UNSPECIFIED
        conversation_flow_state: Optional[ConversationFlowState] = None
        if conversation_flow_id:
            conversation_flow_state = ConversationFlowState.new(
                session_id,
                load_flow_bundle(conversation_flow_id, conversation_flow_region_context_id))
        return cls(
            session_id=session_id,
            agent_director_state=AgentDirectorState(session_id=session_id,
                                                    conversation_flow_id=conversation_flow_id or None),
            welcome_agent_state=WelcomeAgentState(session_id=session_id),
            explore_experiences_director_state=ExploreExperiencesAgentDirectorState(session_id=session_id, country_of_user=country_of_user),
            conversation_memory_manager_state=ConversationMemoryManagerState(session_id=session_id),
            collect_experience_state=CollectExperiencesAgentState(session_id=session_id, country_of_user=country_of_user),
            skills_explorer_agent_state=SkillsExplorerAgentState(session_id=session_id, country_of_user=country_of_user),
            preference_elicitation_agent_state=PreferenceElicitationAgentState(session_id=session_id),
            recommender_advisor_agent_state=RecommenderAdvisorAgentState(session_id=session_id),
            conversation_flow_state=conversation_flow_state
        )


class StateConflictError(Exception):
    """
    Raised when an update that requires a match finds the stored state is not the one it was built from.
    """

    def __init__(self, session_id: int, collection: str):
        super().__init__(f"The {collection} of session {session_id} changed since it was loaded")


class StateUpdate(BaseModel):
    """
    A targeted partial update to one state collection for a session.

    Uses dot-path field names in ``set_fields``, ``unset_fields``, and ``push_fields`` (atomic ``$push``
    appends) so concurrent writers touching disjoint paths (e.g. a conversation turn and background skill
    linking) never overwrite each other.
    """
    collection: str
    set_fields: dict[str, Any] = Field(default_factory=dict)
    unset_fields: list[str] = Field(default_factory=list)
    push_fields: dict[str, Any] = Field(default_factory=dict)
    filter_conditions: dict[str, Any] = Field(default_factory=dict)
    require_match: bool = False
    """Raise :class:`StateConflictError` when ``filter_conditions`` match nothing, instead of doing nothing."""


class ApplicationStateStore(ABC):
    """
    The interface for an application state store
    """

    @abstractmethod
    async def get_state(self, session_id: int) -> ApplicationState:
        """
        Get the application state for a session
        """
        raise NotImplementedError

    @abstractmethod
    async def save_state(self, state: ApplicationState):
        """
        Save the application state for a session
        """
        raise NotImplementedError

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        """
        Apply targeted partial updates to one or more state collections for a session.

        :return: One boolean per ``StateUpdate`` indicating whether its filter matched and the update was applied.
        :raises StateConflictError: if an update with ``require_match`` matches nothing.
        """
        raise NotImplementedError

    @abstractmethod
    async def delete_state(self, session_id: int) -> None:
        """
        Delete the application state for a session
        """
        raise NotImplementedError

    @abstractmethod
    async def get_all_session_ids(self) -> AsyncIterator[int]:
        """
        Get all session ID
        """
        raise NotImplementedError


class IApplicationStateManager(ABC):
    """
    Interface for the application state manager

    Helps in mocking the class in tests
    """

    @abstractmethod
    async def get_state(self, session_id: int) -> ApplicationState:
        """
        Get the application state for a session
        If the state does not exist, a new state is created and stored in
        the store prior to returning it.
        """
        raise NotImplementedError()

    @abstractmethod
    async def save_state(self, state: ApplicationState):
        """
        Save the application state for a session
        """
        raise NotImplementedError()

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        """
        Apply targeted partial updates to one or more state collections for a session.

        :return: One boolean per ``StateUpdate`` indicating whether its filter matched and the update was applied.
        :raises StateConflictError: if an update with ``require_match`` matches nothing.
        """
        raise NotImplementedError()

    @abstractmethod
    async def delete_state(self, session_id: int) -> None:
        """
        Delete the application state for a session
        """
        raise NotImplementedError()

    @abstractmethod
    async def get_all_session_ids(self) -> AsyncIterator[int]:
        """
        Get all application states
        """
        raise NotImplementedError()


class ApplicationStateManager(IApplicationStateManager):
    """
    The application state manager is responsible for managing the application state.
    it delegates the storage and retrieval of the state to an application state store.
    """

    def __init__(self, *,
                 store: ApplicationStateStore,
                 default_country_of_user: Country = Country.UNSPECIFIED,
                 conversation_flow_selector: Optional[IConversationFlowSelector] = None,
                 conversation_flow_region_context_id: str = DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID):
        """
        :param store: Where the state is persisted.
        :param default_country_of_user: The country a new session is created for.
        :param conversation_flow_selector: Chooses the conversation flow a new session runs. Without it, every new
            session runs the legacy flow.
        :param conversation_flow_region_context_id: The region context that flow runs with.
        """
        self._store = store
        self._default_country_of_user = default_country_of_user
        self._conversation_flow_selector = conversation_flow_selector
        self._conversation_flow_region_context_id = conversation_flow_region_context_id
        self.logger = logging.getLogger(self.__class__.__name__)

    async def get_state(self, session_id: int) -> ApplicationState:
        # The store returns None only for genuinely-new sessions; partial
        # state is healed by the store itself. Do not weaken this to
        # new_state+save_state on non-None, or surviving data gets wiped.
        state = await self._store.get_state(session_id)
        if state is None:
            # When creating a new state, use the default country of the user
            # Eventually, we may want to use the country of the user from the user's profile, but for now, we just use the default.
            # The default country is typically deployment-specific
            conversation_flow_id = (await self._conversation_flow_selector.select_flow_id(session_id)
                                    if self._conversation_flow_selector is not None else None)
            state = ApplicationState.new_state(
                session_id=session_id,
                country_of_user=self._default_country_of_user,
                conversation_flow_id=conversation_flow_id,
                conversation_flow_region_context_id=self._conversation_flow_region_context_id
            )
            logging.info("Creating a new application state for session ID %s", session_id)
            await self._store.save_state(state)
        elif state.conversation_flow_state is not None:
            # The flow state is only ever inserted, so it holds the flow the session started on. The id on the director
            # can be overwritten when two requests create the session at once and select different flows (e.g. assigning
            # an arm failed for one), or when a failed read made a session look new.
            state.agent_director_state.conversation_flow_id = state.conversation_flow_state.pinned.flow_id
        return state

    async def save_state(self, state: ApplicationState):
        return await self._store.save_state(state)

    async def update_state(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        return await self._store.update_state(session_id, updates)

    async def delete_state(self, session_id: int) -> None:
        return await self._store.delete_state(session_id)

    async def get_all_session_ids(self) -> AsyncIterator[int]:
        raise NotImplementedError("Not implemented yet")
