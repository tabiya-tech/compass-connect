from typing import AsyncIterator
from unittest.mock import AsyncMock

import pytest

from app.application_state import ApplicationState, ApplicationStateManager, ApplicationStateStore
from app.conversation_flows.flow_selector import IConversationFlowSelector
from app.countries import Country
from app.users.generate_session_id import generate_new_session_id


class _StubStore(ApplicationStateStore):
    """Stub store that records which methods the manager invokes."""

    def __init__(self, get_state_return: ApplicationState | None):
        self._get_state_return = get_state_return
        self.save_state_mock = AsyncMock()
        self.get_state_mock = AsyncMock(return_value=get_state_return)

    async def get_state(self, session_id: int):  # type: ignore[override]
        return await self.get_state_mock(session_id)

    async def save_state(self, state: ApplicationState):
        await self.save_state_mock(state)

    async def delete_state(self, session_id: int) -> None:
        raise NotImplementedError

    async def get_all_session_ids(self) -> AsyncIterator[int]:  # type: ignore[override]
        raise NotImplementedError


class TestApplicationStateManagerGetState:
    """
    Tests that the manager only calls new_state+save_state when the store
    signals a genuinely-new session -- never when the store hands back an
    existing (possibly healed) state.
    """

    @pytest.mark.asyncio
    async def test_get_state_does_not_invoke_new_state_when_store_returns_healed_state(self):
        # GIVEN a store that has a session with existing (partially-corrupt but
        # self-healed) state to hand back
        given_session_id = generate_new_session_id()
        given_healed_state = ApplicationState.new_state(
            session_id=given_session_id, country_of_user=Country.ZAMBIA
        )
        # AND a marker so we can tell if the state was replaced with a default
        given_healed_state.collect_experience_state.country_of_user = Country.ZAMBIA

        store = _StubStore(get_state_return=given_healed_state)
        manager = ApplicationStateManager(store=store, default_country_of_user=Country.UNSPECIFIED)

        # WHEN the manager fetches the state
        actual_state = await manager.get_state(given_session_id)

        # THEN the manager returns the healed state exactly as received
        assert actual_state is given_healed_state
        assert actual_state.collect_experience_state.country_of_user == Country.ZAMBIA

        # AND the manager did NOT call save_state on the store -- which would
        # have been the destructive behaviour that overwrote user data
        store.save_state_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_get_state_creates_and_saves_new_state_only_when_store_returns_none(self):
        # GIVEN a store that reports "no state for this session"
        given_session_id = generate_new_session_id()
        store = _StubStore(get_state_return=None)
        manager = ApplicationStateManager(store=store, default_country_of_user=Country.ZAMBIA)

        # WHEN the manager fetches the state
        actual_state = await manager.get_state(given_session_id)

        # THEN a fresh state is returned
        assert actual_state is not None
        assert actual_state.session_id == given_session_id

        # AND the fresh state is persisted via save_state
        store.save_state_mock.assert_awaited_once()
        saved_arg = store.save_state_mock.await_args.args[0]
        assert saved_arg.session_id == given_session_id


A_CONVERSATION_FLOW_ID = "compass_lite"


class TestNewStateWithAConversationFlow:
    """
    Tests for creating a session that runs a conversation flow.

    With no flow configured a session is exactly what it was before the harness existed, which is what
    keeps every running deployment on the legacy flow.
    """

    def test_a_session_with_no_flow_configured_has_no_flow_state(self):
        # GIVEN a deployment that configures no conversation flow
        # WHEN a session is created
        actual_state = ApplicationState.new_state(session_id=generate_new_session_id())

        # THEN expect a legacy session
        assert actual_state.conversation_flow_state is None
        assert actual_state.agent_director_state.conversation_flow_id is None

    def test_a_session_with_a_flow_pins_it_and_starts_the_flow_state_on_it(self):
        # GIVEN a deployment that runs the lite flow
        given_session_id = generate_new_session_id()

        # WHEN a session is created
        actual_state = ApplicationState.new_state(session_id=given_session_id,
                                                  conversation_flow_id=A_CONVERSATION_FLOW_ID)

        # THEN expect the flow to be pinned on the session, so a later config change does not move it
        assert actual_state.agent_director_state.conversation_flow_id == A_CONVERSATION_FLOW_ID
        assert actual_state.conversation_flow_state is not None
        assert actual_state.conversation_flow_state.session_id == given_session_id
        assert actual_state.conversation_flow_state.pinned.flow_id == A_CONVERSATION_FLOW_ID
        assert actual_state.conversation_flow_state.pinned.flow_hash

    @pytest.mark.asyncio
    async def test_the_manager_creates_new_sessions_on_the_selected_flow(self):
        # GIVEN a deployment that selects the lite flow for new sessions, and a session that does not exist yet
        given_session_id = generate_new_session_id()
        store = _StubStore(get_state_return=None)
        given_selector = AsyncMock(spec=IConversationFlowSelector)
        given_selector.select_flow_id.return_value = A_CONVERSATION_FLOW_ID
        manager = ApplicationStateManager(store=store,
                                          default_country_of_user=Country.KENYA,
                                          conversation_flow_selector=given_selector)

        # WHEN the manager fetches the state
        actual_state = await manager.get_state(given_session_id)

        # THEN expect the flow to be selected for that session
        given_selector.select_flow_id.assert_awaited_once_with(given_session_id)
        # AND the new session to run it
        assert actual_state.agent_director_state.conversation_flow_id == A_CONVERSATION_FLOW_ID
        assert actual_state.conversation_flow_state is not None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_started_flow_id, given_selected_flow_id", [
        (None, A_CONVERSATION_FLOW_ID),
        (A_CONVERSATION_FLOW_ID, None),
    ], ids=["started on the legacy flow", "started on a conversation flow"])
    async def test_a_session_that_has_started_keeps_its_flow(self, given_started_flow_id: str | None,
                                                             given_selected_flow_id: str | None):
        # GIVEN a session that has started on one flow
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=given_started_flow_id)
        # AND a deployment that now selects another one for new sessions
        given_selector = AsyncMock(spec=IConversationFlowSelector)
        given_selector.select_flow_id.return_value = given_selected_flow_id
        manager = ApplicationStateManager(store=_StubStore(get_state_return=given_state),
                                          conversation_flow_selector=given_selector)

        # WHEN the manager fetches the state
        actual_state = await manager.get_state(given_session_id)

        # THEN expect the session to still run the flow it started on
        assert actual_state.agent_director_state.conversation_flow_id == given_started_flow_id
        # AND no flow to be selected, so its user is not assigned an arm either
        given_selector.select_flow_id.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_overwritten_flow_id", [None, "compass_lite_breadth_first"])
    async def test_a_session_whose_flow_id_was_overwritten_goes_back_to_the_flow_it_started_on(
            self, given_overwritten_flow_id: str | None):
        # GIVEN a session that started on a conversation flow
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        # AND whose flow id was overwritten, by a request that created the session at the same time
        given_state.agent_director_state.conversation_flow_id = given_overwritten_flow_id
        manager = ApplicationStateManager(store=_StubStore(get_state_return=given_state))

        # WHEN the manager fetches the state
        actual_state = await manager.get_state(given_session_id)

        # THEN expect the session to run the flow it started on, the one its progress is for
        assert actual_state.agent_director_state.conversation_flow_id == A_CONVERSATION_FLOW_ID
