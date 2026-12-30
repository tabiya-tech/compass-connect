from datetime import datetime, timedelta, timezone
import logging
import os
import shutil
import tempfile

import pytest

from app.agent.agent_director.abstract_agent_director import ConversationPhase
from app.agent.experience.experience_entity import ExperienceEntity
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import DiveInPhase, ExperienceState
from app.application_state import ApplicationState, StateConflictError
from app.conversation_flows.state import LINKING_LEASE_SECONDS, ConversationFlowExperience
from app.conversation_flows.state_updates import (
    claim_skill_linking_update,
    diff_flow_state,
    linked_skills_explore_state_updates,
    linked_skills_update,
    release_skill_linking_update,
)
from app.store.in_memory_application_state_store import InMemoryApplicationStateStore
from app.store.json_application_state_store import JSONApplicationStateStore
from common_libs.test_utilities import get_random_session_id


@pytest.fixture(name="temp_json_dir")
def _temp_json_dir():
    """Create a temporary directory for JSON files"""
    temp_dir = tempfile.mkdtemp()
    yield temp_dir
    # Clean up after test
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)


@pytest.fixture(name="mock_application_state")
def _mock_application_state():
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
    for given_store in (JSONApplicationStateStore(temp_json_dir), InMemoryApplicationStateStore()):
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
        await given_store.save_state(given_state)

        # WHEN save_state is called again with a modified flow state
        given_flow_before = given_state.conversation_flow_state.snapshot()
        given_state.conversation_flow_state.turn_tracking.questions_used = 42
        await given_store.save_state(given_state)

        # THEN save_state does not overwrite the existing flow state
        actual_after_save = await given_store.get_state(given_session_id)
        assert actual_after_save.conversation_flow_state.turn_tracking.questions_used == 0

        # WHEN update_state applies a turn diff and a background linked_skills_update
        given_turn_update = diff_flow_state(given_flow_before, given_state.conversation_flow_state)
        assert given_turn_update is not None
        actual_turn_applied = await given_store.update_state(given_session_id, [given_turn_update])
        actual_skills_applied = await given_store.update_state(
            given_session_id,
            [linked_skills_update(given_exp.uuid, top_skills=[], remaining_skills=[], normalized_title="Car Washer")],
        )

        # THEN both updates report True and are reflected cleanly
        assert actual_turn_applied == [True]
        assert actual_skills_applied == [True]
        actual_after_update = await given_store.get_state(given_session_id)
        assert actual_after_update.conversation_flow_state.turn_tracking.questions_used == 42
        assert actual_after_update.conversation_flow_state.experiences[0].skills_linked is True
        assert actual_after_update.conversation_flow_state.experiences[0].normalized_title == "Car Washer"


@pytest.mark.asyncio
async def test_json_and_in_memory_stores_support_skill_linking_lease_filters(temp_json_dir):
    """Both JSONApplicationStateStore and InMemoryApplicationStateStore enforce $or and $lt lease filters."""
    for given_store in (JSONApplicationStateStore(temp_json_dir), InMemoryApplicationStateStore()):
        # GIVEN a conversation flow session with one PENDING experience
        given_session_id = get_random_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            skill_linking_status="PENDING",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await given_store.save_state(given_state)

        # WHEN a worker claims the lease while none is held
        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        actual_claimed = await given_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t0,
                stale_before=given_t0 - timedelta(seconds=LINKING_LEASE_SECONDS),
            )],
        )
        # THEN the claim succeeds and records the lease timestamp
        assert actual_claimed == [True]
        assert (await given_store.get_state(given_session_id)).conversation_flow_state.experiences[0].linking_started_at == given_t0

        # WHEN a second worker tries to claim while the lease is active
        given_t1 = given_t0 + timedelta(seconds=30)
        actual_reclaimed_active = await given_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_attempts=1,
            )],
        )
        # THEN the claim is rejected and the original lease stays intact
        assert actual_reclaimed_active == [False]
        assert (await given_store.get_state(given_session_id)).conversation_flow_state.experiences[0].linking_started_at == given_t0

        # WHEN the lease expires and another worker reclaims it
        given_t2 = given_t0 + timedelta(seconds=LINKING_LEASE_SECONDS + 5)
        actual_reclaimed_stale = await given_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t2,
                stale_before=given_t2 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_attempts=1,
            )],
        )
        # THEN the claim succeeds with the new timestamp
        assert actual_reclaimed_stale == [True]
        assert (await given_store.get_state(given_session_id)).conversation_flow_state.experiences[0].linking_started_at == given_t2

        # WHEN the original worker tries to release its superseded lease
        actual_released_wrong = await given_store.update_state(
            given_session_id,
            [release_skill_linking_update(given_exp.uuid, started_at=given_t0)],
        )
        # THEN it is a no-op
        assert actual_released_wrong == [False]
        assert (await given_store.get_state(given_session_id)).conversation_flow_state.experiences[0].linking_started_at == given_t2

        # WHEN the current lease holder releases its lease
        actual_released = await given_store.update_state(
            given_session_id,
            [release_skill_linking_update(given_exp.uuid, started_at=given_t2)],
        )
        # THEN the lease is cleared
        assert actual_released == [True]
        assert (await given_store.get_state(given_session_id)).conversation_flow_state.experiences[0].linking_started_at is None

        # WHEN update_state is called with empty updates or for a nonexistent session
        assert await given_store.update_state(given_session_id, []) == []
        assert await given_store.update_state(
            get_random_session_id(),
            [release_skill_linking_update(given_exp.uuid, started_at=given_t2)],
        ) == [False]


@pytest.mark.asyncio
async def test_json_and_in_memory_stores_reject_an_overlapping_turn(temp_json_dir):
    """Both stores raise StateConflictError for a turn that started from a state another turn has since replaced."""
    for store in (JSONApplicationStateStore(temp_json_dir), InMemoryApplicationStateStore()):
        # GIVEN two turns that started from the same saved state
        given_session_id = get_random_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
        await store.save_state(given_state)
        given_before = given_state.conversation_flow_state
        given_first, given_second = given_before.snapshot(), given_before.snapshot()
        given_first.turn_tracking.questions_used = 1
        given_second.turn_tracking.questions_used = 2

        # WHEN both are saved
        await store.update_state(given_session_id, [diff_flow_state(given_before, given_first)])
        # THEN expect the second one to be rejected
        with pytest.raises(StateConflictError):
            await store.update_state(given_session_id, [diff_flow_state(given_before, given_second)])

        # AND expect the first one to be kept
        actual_state = await store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.turn_tracking.questions_used == 1
        assert actual_state.conversation_flow_state.turn_revision == 1


@pytest.mark.asyncio
async def test_in_memory_store_get_state_returns_detached_copy():
    """get_state() returns a deep copy so mutating it and calling save_state() preserves insert-only flow state."""
    # GIVEN an InMemoryApplicationStateStore with a saved conversation flow state
    store = InMemoryApplicationStateStore()
    given_session_id = get_random_session_id()
    given_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
    await store.save_state(given_state)

    # AND getting a nonexistent session returns None
    assert await store.get_state(given_session_id + 1) is None

    # WHEN a caller loads the state, mutates conversation_flow_state in place, and calls save_state()
    loaded_state = await store.get_state(given_session_id)
    assert loaded_state is not None
    loaded_state.conversation_flow_state.turn_tracking.questions_used = 99
    await store.save_state(loaded_state)

    # THEN the stored conversation_flow_state preserves the original insert-only value
    actual_state = await store.get_state(given_session_id)
    assert actual_state is not None
    assert actual_state.conversation_flow_state.turn_tracking.questions_used == 0


@pytest.mark.asyncio
async def test_json_store_save_state_recovers_from_corrupt_existing_file(temp_json_dir, caplog):
    """save_state() recovers from a truncated/corrupt existing JSON file and overwrites it cleanly."""
    # GIVEN a JSON store with a truncated/corrupt state.json file on disk
    store = JSONApplicationStateStore(temp_json_dir)
    given_session_id = get_random_session_id()
    given_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
    given_state.conversation_flow_state.turn_tracking.questions_used = 7

    session_dir = os.path.join(temp_json_dir, str(given_session_id))
    os.makedirs(session_dir, exist_ok=True)
    with open(os.path.join(session_dir, "state.json"), "w", encoding="utf-8") as f:
        f.write("{truncated json")

    # WHEN save_state() is called with a new valid snapshot
    with caplog.at_level(logging.WARNING):
        await store.save_state(given_state)

    # THEN a warning is logged and the state is saved cleanly without raising JSONDecodeError
    assert any("corrupt" in record.message for record in caplog.records)
    actual_state = await store.get_state(given_session_id)
    assert actual_state is not None
    assert actual_state.conversation_flow_state.turn_tracking.questions_used == 7


@pytest.mark.asyncio
async def test_json_store_overwrite_insert_only_replaces_flow_state(temp_json_dir):
    """JSONApplicationStateStore(overwrite_insert_only=True).save_state() replaces existing conversation_flow_state."""
    # GIVEN a JSON store with overwrite_insert_only=True and an existing saved flow state
    store = JSONApplicationStateStore(temp_json_dir, overwrite_insert_only=True)
    given_session_id = get_random_session_id()
    given_initial_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
    await store.save_state(given_initial_state)

    # WHEN save_state() is called again with an updated conversation_flow_state
    given_updated_state = ApplicationState.new_state(session_id=given_session_id, conversation_flow_id="compass_lite")
    given_updated_state.conversation_flow_state.turn_tracking.questions_used = 15
    await store.save_state(given_updated_state)

    # THEN the stored conversation_flow_state is replaced with the new snapshot
    actual_state = await store.get_state(given_session_id)
    assert actual_state is not None
    assert actual_state.conversation_flow_state.turn_tracking.questions_used == 15


@pytest.mark.asyncio
async def test_json_store_update_state_supports_push_fields_and_array_ne_filter(temp_json_dir):
    """update_state() applies push_fields with array-element $ne filtering cleanly in JSON."""
    # GIVEN a JSON store with an experience in LINKING_RANKING and an empty explored_experiences list
    store = JSONApplicationStateStore(temp_json_dir)
    given_session_id = get_random_session_id()
    given_state = ApplicationState.new_state(session_id=given_session_id)
    given_entity = ExperienceEntity(uuid="exp-json-1", experience_title="Tutoring")
    given_state.explore_experiences_director_state.experiences_state[given_entity.uuid] = ExperienceState(
        dive_in_phase=DiveInPhase.LINKING_RANKING,
        experience=given_entity,
    )
    given_state.explore_experiences_director_state.explored_experiences = []
    await store.save_state(given_state)

    given_updates = linked_skills_explore_state_updates(
        given_entity, editable=get_editable_experience(given_entity))

    # WHEN applied twice
    actual_first = await store.update_state(given_session_id, given_updates)
    actual_second = await store.update_state(given_session_id, given_updates)

    # THEN the first run appends the experience and the second run avoids duplicating it
    assert actual_first == [True, True]
    assert actual_second == [True, False]
    actual_state = await store.get_state(given_session_id)
    assert actual_state is not None
    assert actual_state.explore_experiences_director_state.experiences_state[given_entity.uuid].dive_in_phase == (
        DiveInPhase.PROCESSED
    )
    assert [e.uuid for e in actual_state.explore_experiences_director_state.explored_experiences] == [
        given_entity.uuid
    ]


@pytest.mark.asyncio
async def test_json_and_in_memory_stores_fence_linked_skills_by_started_at_and_input_version(temp_json_dir):
    """Both JSON and InMemory stores enforce started_at lease ownership and linking_input_version guards."""
    for store in (JSONApplicationStateStore(temp_json_dir), InMemoryApplicationStateStore()):
        # GIVEN a PENDING experience at version 0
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

        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_t1 = given_t0 + timedelta(seconds=LINKING_LEASE_SECONDS + 5)

        # WHEN Worker A claims at t0 and Worker B reclaims after expiry at t1
        assert await store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t0,
                stale_before=given_t0 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=0,
            )],
        ) == [True]
        assert await store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=0,
                expected_attempts=1,
            )],
        ) == [True]

        # THEN Worker A's stale commit is rejected
        assert await store.update_state(
            given_session_id,
            [linked_skills_update(
                given_exp.uuid,
                top_skills=[],
                remaining_skills=[],
                normalized_title="Stale",
                started_at=given_t0,
                expected_input_version=0,
            )],
        ) == [False]

        # WHEN a turn updates the title (bumping linking_input_version to 1 and clearing the lease)
        turn_before = (await store.get_state(given_session_id)).conversation_flow_state
        turn_after = turn_before.snapshot()
        turn_after.experiences[0].title = "Detailer"
        await store.update_state(given_session_id, [diff_flow_state(turn_before, turn_after)])

        # THEN claiming or committing at version 0 fails, while claiming and committing at version 1 succeeds
        assert await store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=0,
            )],
        ) == [False]
        assert await store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=1,
            )],
        ) == [True]
        assert await store.update_state(
            given_session_id,
            [linked_skills_update(
                given_exp.uuid,
                top_skills=[],
                remaining_skills=[],
                normalized_title="Detailer",
                started_at=given_t1,
                expected_input_version=1,
            )],
        ) == [True]
