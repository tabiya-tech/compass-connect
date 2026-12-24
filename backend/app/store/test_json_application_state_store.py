import os
import shutil
import tempfile

import pytest

from app.agent.agent_director.abstract_agent_director import ConversationPhase
from app.application_state import ApplicationState
from app.store.json_application_state_store import JSONApplicationStateStore
from common_libs.test_utilities import get_random_session_id


@pytest.fixture
def temp_json_dir():
    """Create a temporary directory for JSON files"""
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    # Clean up after test
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)


@pytest.fixture
def mock_application_state():
    """Create a mock ApplicationState for testing"""
    return ApplicationState.new_state(session_id=get_random_session_id())


@pytest.mark.asyncio
async def test_json_store_initialization(temp_json_dir):
    """Test that the JSON store initializes correctly"""
    # GIVEN a temporary directory
    # WHEN creating a JSONApplicationStateStore
    JSONApplicationStateStore(temp_json_dir)

    # THEN the directory should exist
    assert os.path.exists(temp_json_dir)
    # AND it should be empty initially
    assert len(os.listdir(temp_json_dir)) == 0


@pytest.mark.asyncio
async def test_json_store_save_and_get_state(temp_json_dir, mock_application_state):
    """Test saving and retrieving a state from the JSON store"""
    # GIVEN a JSON store and a mock application state
    store = JSONApplicationStateStore(temp_json_dir)

    # WHEN saving the state
    await store.save_state(mock_application_state)

    # THEN a file should exist for this session
    expected_file = os.path.join(temp_json_dir, str(mock_application_state.session_id), "state.json")
    assert os.path.exists(expected_file)

    # AND the state should be retrievable
    retrieved_state = await store.get_state(mock_application_state.session_id)
    assert retrieved_state is not None
    assert retrieved_state.session_id == mock_application_state.session_id


@pytest.mark.asyncio
async def test_json_store_get_nonexistent_state(temp_json_dir):
    """Test retrieving a nonexistent state from the JSON store"""
    # GIVEN a JSON store
    store = JSONApplicationStateStore(temp_json_dir)

    # WHEN trying to get a nonexistent state
    state = await store.get_state(999)

    # THEN the result should be None
    assert state is None


@pytest.mark.asyncio
async def test_json_store_update_existing_state(temp_json_dir, mock_application_state):
    """Test updating an existing state in the JSON store"""
    # GIVEN a JSON store with an existing state
    store = JSONApplicationStateStore(temp_json_dir)
    await store.save_state(mock_application_state)

    # WHEN updating the state
    modified_state = ApplicationState.new_state(session_id=mock_application_state.session_id)
    modified_state.agent_director_state.current_phase = ConversationPhase.COUNSELING
    await store.save_state(modified_state)

    # THEN the updated state should be retrievable
    retrieved_state = await store.get_state(mock_application_state.session_id)
    assert retrieved_state is not None
    assert retrieved_state.agent_director_state.current_phase == ConversationPhase.COUNSELING


@pytest.mark.asyncio
async def test_json_store_get_all_session_ids(temp_json_dir, mock_application_state):
    """Test getting all session IDs from the JSON store"""
    # GIVEN a JSON store with multiple states
    store = JSONApplicationStateStore(temp_json_dir)

    # Create and save multiple states
    state1 = mock_application_state
    state2 = ApplicationState.new_state(session_id=get_random_session_id())

    await store.save_state(state1)
    await store.save_state(state2)

    # WHEN getting all session IDs
    session_ids = []
    async for session_id in store.get_all_session_ids():
        session_ids.append(session_id)

    # THEN all session IDs should be returned
    assert len(session_ids) == 2
    assert state1.session_id in session_ids
    assert state2.session_id in session_ids


@pytest.mark.asyncio
async def test_json_store_ensure_directory_exists():
    """Test that the JSON store creates the directory if it doesn't exist"""
    # GIVEN a non-existent directory path
    with tempfile.TemporaryDirectory() as temp_dir:
        store_dir = os.path.join(temp_dir, "nonexistent")

        # WHEN creating a JSON store
        JSONApplicationStateStore(store_dir)

        # THEN the directory should be created
        assert os.path.exists(store_dir)
        assert os.path.isdir(store_dir)


@pytest.mark.asyncio
async def test_json_store_delete_state(temp_json_dir, mock_application_state):
    """Test deleting a state from the JSON store"""
    # GIVEN a JSON store with an existing state
    store = JSONApplicationStateStore(temp_json_dir)
    await store.save_state(mock_application_state)

    # WHEN deleting the state
    result = await store.delete_state(mock_application_state.session_id)

    # THEN the deletion should be successful
    assert result is True

    # AND the file should no longer exist
    expected_file = os.path.join(temp_json_dir, f"{mock_application_state.session_id}.json")
    assert not os.path.exists(expected_file)

    # AND the state should no longer be retrievable
    retrieved_state = await store.get_state(mock_application_state.session_id)
    assert retrieved_state is None


@pytest.mark.asyncio
async def test_json_and_in_memory_stores_support_update_state_and_non_overwrite_flow_state(temp_json_dir):
    """Both JSONApplicationStateStore and InMemoryApplicationStateStore support partial updates and preserve flow state on save_state."""
    from app.conversation_flows.state import ConversationFlowExperience
    from app.conversation_flows.state_updates import diff_flow_state, linked_skills_update
    from app.store.in_memory_application_state_store import InMemoryApplicationStateStore

    for store in (JSONApplicationStateStore(temp_json_dir), InMemoryApplicationStateStore()):
        # GIVEN a conversation flow session with one experience
        given_session_id = get_random_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            skill_linking_status="PENDING",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await store.save_state(given_state)

        # WHEN save_state is called again with a modified flow state
        given_flow_before = given_state.conversation_flow_state.snapshot()
        given_state.conversation_flow_state.turn_tracking.questions_used = 42
        await store.save_state(given_state)

        # THEN save_state does not overwrite the existing flow state
        actual_after_save = await store.get_state(given_session_id)
        assert actual_after_save.conversation_flow_state.turn_tracking.questions_used == 0

        # WHEN update_state applies a turn diff and a background linked_skills_update
        given_turn_update = diff_flow_state(given_flow_before, given_state.conversation_flow_state)
        assert given_turn_update is not None
        await store.update_state(given_session_id, [given_turn_update])
        await store.update_state(
            given_session_id,
            [linked_skills_update(given_exp.uuid, top_skills=[], remaining_skills=[], normalized_title="Car Washer")],
        )

        # THEN both updates are reflected cleanly
        actual_after_update = await store.get_state(given_session_id)
        assert actual_after_update.conversation_flow_state.turn_tracking.questions_used == 42
        assert actual_after_update.conversation_flow_state.experiences[0].skills_linked is True
        assert actual_after_update.conversation_flow_state.experiences[0].normalized_title == "Car Washer"
