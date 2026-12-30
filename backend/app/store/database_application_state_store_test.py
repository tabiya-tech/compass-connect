import asyncio
import logging.config
import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.agent.agent_director.abstract_agent_director import ConversationPhase as AgentDirectorConversationPhase
from app.agent.agent_types import AgentInput, AgentOutput, AgentType, LLMStats
from app.agent.collect_experiences_agent import CollectedData
from app.agent.experience import ExperienceEntity, Timeline, WorkType
from app.agent.experience.experience_entity import ResponsibilitiesData
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import ConversationPhase as ExploreExperiencesConversationPhase, \
    ExperienceState, DiveInPhase
from app.application_state import ApplicationState, StateConflictError, StateUpdate
from app.conversation_flows.state import LINKING_LEASE_SECONDS, ConversationFlowExperience, next_experience_id
from app.conversation_flows.state_updates import (
    claim_skill_linking_update,
    diff_flow_state,
    linked_skills_explore_state_updates,
    linked_skills_update,
    release_skill_linking_update,
    user_edits_update,
)
from app.conversation_memory.conversation_memory_types import ConversationHistory, ConversationTurn
from app.countries import Country
from app.server_dependencies.database_collections import Collections
from app.store.database_application_state_store import DatabaseApplicationStateStore
from app.users.generate_session_id import generate_new_session_id
from app.vector_search.esco_entities import SkillEntity, OccupationSkillEntity, OccupationEntity, AssociatedSkillEntity
from common_libs.test_utilities.guard_caplog import guard_caplog
from conftest import random_db_name

logger = logging.getLogger()

A_CONVERSATION_FLOW_ID = "compass_lite"


@pytest.fixture(scope='function')
def in_memory_db(in_memory_mongo_server) -> AsyncIOMotorDatabase:
    in_memory_db = AsyncIOMotorClient(
        in_memory_mongo_server.connection_string,
        tlsAllowInvalidCertificates=True
    ).get_database(random_db_name())

    return in_memory_db


@pytest.fixture(scope='function')
def database_application_state_store(in_memory_db) -> DatabaseApplicationStateStore:
    return DatabaseApplicationStateStore(in_memory_db)


def update_welcome_agent_state(application_state: ApplicationState):
    application_state.welcome_agent_state.is_first_encounter = random.choice([True, False])  # nosec B311 # random is used for testing purposes
    application_state.welcome_agent_state.country_of_user = random.choice(list(Country)) # nosec B311 # random is used for testing purposes
    application_state.welcome_agent_state.user_started_discovery = random.choice([True, False])  # nosec B311 # random is used for testing purposes


def update_agent_director_state(application_state: ApplicationState):
    application_state.agent_director_state.current_phase = random.choice(
        list(AgentDirectorConversationPhase))  # nosec B311 # random is used for testing purposes
    application_state.agent_director_state.conversation_conducted_at = datetime.now(timezone.utc)


def generate_random_experience(index: int) -> ExperienceEntity:
    return ExperienceEntity(
        uuid=str(uuid4()),
        experience_title=f"Experience {index}",
        company=f"Company {index}",
        location=f"Location {index}",
        timeline=Timeline(start=f"2020-01-{index}", end=f"2022-02-{index}"),
        work_type=random.choice(list(WorkType)),  # nosec B311 # random is used for testing purposes
        responsibilities=ResponsibilitiesData(responsibilities=[f"Responsibility {index}"]),
        questions_and_answers=[(f"Question {index}", f"Answer {index}")],
        summary=f"Summary for experience {index}",
        esco_occupations=[
            OccupationSkillEntity(
                occupation=OccupationEntity(
                    id=f"Occupation {index}",
                    UUID=str(uuid4()),
                    modelId=str(ObjectId()),
                    preferredLabel=f"preferred label {index}",
                    altLabels=[f"label {index}", f"label {index + 1}"],
                    description=f"Occupation description {index}",
                    scopeNote=f"Occupation Scope note {index}",
                    originUUID=str(uuid4()),
                    UUIDHistory=[str(uuid4())],
                    score=0.5,
                    code=f"ESCO-{index}"
                ),
                associated_skills=[
                    AssociatedSkillEntity(
                        id=f"Skill {index}",
                        UUID=str(uuid4()),
                        modelId=str(ObjectId()),
                        preferredLabel=f"preferred label {index}",
                        altLabels=[f"label {index}", f"label {index + 1}"],
                        description=f"Skill description {index} ",
                        scopeNote=f"Skill Scope note {index}",
                        originUUID=str(uuid4()),
                        UUIDHistory=[str(uuid4())],
                        score=0.5,
                        skillType=random.choice(['skill/competence', 'knowledge', 'language', 'attitude', '']),  # nosec B311 # random is used for testing purposes
                        relationType=random.choice(['essential', 'optional', '']),  # nosec B311 # random is used for testing purposes
                        signallingValueLabel=random.choice(['high', 'medium', 'low', ''])  # nosec B311 # random is used for testing purposes
                    )
                ]
            )
        ],
        top_skills=[
            SkillEntity(
                id=f"Skill {index}",
                UUID=str(uuid4()),
                modelId=str(ObjectId()),
                preferredLabel=f"preferred label {index}",
                altLabels=[f"label {index}", f"label {index + 1}"],
                description=f"Skill description {index} ",
                scopeNote=f"Skill Scope note {index}",
                originUUID=str(uuid4()),
                UUIDHistory=[str(uuid4)],
                score=0.5,
                skillType=random.choice(['skill/competence', 'knowledge', 'language', 'attitude', ''])  # nosec B311 # random is used for testing purposes
            )
        ],
        remaining_skills=[
            SkillEntity(
                id=f"Remaining Skill {index}",
                UUID=str(uuid4()),
                modelId=str(ObjectId()),
                preferredLabel=f"Remaining preferred label {index}",
                altLabels=[f"Remaining label {index}", f"label {index + 1}"],
                description=f"Remaining Skill description {index} ",
                scopeNote=f"Remaining Skill Scope note {index}",
                originUUID=str(uuid4()),
                UUIDHistory=[str(uuid4)],
                score=0.5,
                skillType=random.choice(['skill/competence', 'knowledge', 'language', 'attitude', ''])  # nosec B311 # random is used for testing purposes
            )
        ])


def generate_experience_states(count: int) -> dict[str, ExperienceState]:
    _experience_states = {}
    for i in range(count):
        experience = generate_random_experience(i)

        _experience_states[experience.uuid] = ExperienceState(
            dive_in_phase=random.choice(list(DiveInPhase)),  # nosec B311 # random is used for testing purposes
            experience=experience
        )

    return _experience_states


def update_explore_experiences_director_state(application_state: ApplicationState):
    application_state.explore_experiences_director_state.current_experience_uuid = str(uuid4())
    application_state.explore_experiences_director_state.conversation_phase = random.choice(
        list(ExploreExperiencesConversationPhase))  # nosec B311 # random is used for testing purposes
    experience_states = generate_experience_states(5)
    application_state.explore_experiences_director_state.experiences_state = experience_states
    # Set explored_experiences as subset where dive_in_phase == PROCESSED
    processed_experiences = [
        get_editable_experience(state.experience)
        for state in experience_states.values()
        if state.dive_in_phase == DiveInPhase.PROCESSED
    ]
    application_state.explore_experiences_director_state.explored_experiences = processed_experiences

    # Mimic the upgrade logic that runs during get_state
    # When explored_experiences exist, initial_experiences_snapshot should be populated
    if processed_experiences and application_state.preference_elicitation_agent_state.initial_experiences_snapshot is None:
        from app.agent.experience.experience_entity import ExperienceEntity
        application_state.preference_elicitation_agent_state.initial_experiences_snapshot = [
            ExperienceEntity(
                **exp.model_dump(exclude={'top_skills', 'remaining_skills'}),
                top_skills=[skill for _, skill in exp.top_skills] if exp.top_skills else [],
                remaining_skills=[skill for _, skill in exp.remaining_skills] if exp.remaining_skills else []
            )
            for exp in processed_experiences
        ]


def generate_history(index) -> ConversationHistory:
    return ConversationHistory(turns=[
        ConversationTurn(
            index=index,
            input=AgentInput(message=f"input {index}", is_artificial=index % 2 == 0),
            output=AgentOutput(
                message_for_user=f"output {index}", finished=index % 2 == 1,
                agent_type=random.choice(list(AgentType)),  # nosec B311 # random is used for testing purposes
                agent_response_time_in_sec=0.5, llm_stats=[
                    LLMStats(
                        error=f"error {index}",
                        prompt_token_count=100 * index,
                        response_token_count=200 * index,
                        response_time_in_sec=0.5 * index
                    )
                ]
            )
        )
    ])


def update_conversation_memory_manager_state(application_state: ApplicationState):
    # Set the conversation memory manager state to a new state with a different conversation history
    application_state.conversation_memory_manager_state.all_history = generate_history(5)
    application_state.conversation_memory_manager_state.unsummarized_history = generate_history(3)
    application_state.conversation_memory_manager_state.to_be_summarized_history = generate_history(2)
    application_state.conversation_memory_manager_state.summary = " ".join([f"summary {i}" for i in range(10)])


def generate_collected_data(index) -> CollectedData:
    return CollectedData(
        index=index,
        uuid=str(uuid4()),
        defined_at_turn_number=index,
        experience_title=f"Experience {index}",
        company="Company",
        location="Location",
        start_date="2020-01-01",
        end_date="2021-01-01",
        paid_work=True,
        work_type=random.choice(list(WorkType))  # nosec B311 # random is used for testing purposes
    )


def update_collect_experience_state(application_state: ApplicationState):
    # Set the collect experience state to a new state with a different conversation history
    application_state.collect_experience_state.collected_data = [generate_collected_data(i) for i in range(5)]
    application_state.collect_experience_state.unexplored_types = [WorkType.UNSEEN_UNPAID]
    application_state.collect_experience_state.explored_types = [WorkType.FORMAL_SECTOR_UNPAID_TRAINEE_WORK]
    application_state.collect_experience_state.first_time_visit = random.choice([True, False])  # nosec B311 # random is used for testing purposes


def update_skills_explorer_agent_state(application_state: ApplicationState):
    # Set the skill explorer agent state to a new state with a different conversation history
    application_state.skills_explorer_agent_state.first_time_for_experience = {
        str(uuid4()): random.choice([True, False])}  # nosec B311 # random is used for testing purposes
    application_state.skills_explorer_agent_state.experiences_explored = [str(uuid4()) for _ in range(5)]
    application_state.skills_explorer_agent_state.country_of_user=random.choice(list(Country))  # nosec B311 # random is used for testing purposes
    application_state.skills_explorer_agent_state.question_asked_until_now = ["Question 1", "Question 2", "Question 3"]
    application_state.skills_explorer_agent_state.answers_provided= ["Answer 1", "Answer 2", "Answer 3"]


def get_test_application_state(given_session_id: int) -> ApplicationState:
    # Create a state with unique data
    state = ApplicationState.new_state(session_id=given_session_id)
    # Update all state components to have unique data
    update_agent_director_state(state)
    update_welcome_agent_state(state)
    update_explore_experiences_director_state(state)
    update_conversation_memory_manager_state(state)
    update_collect_experience_state(state)
    update_skills_explorer_agent_state(state)
    return state


class TestDatabaseApplicationStateStore:
    """
    Test class for the DatabaseApplicationStateStore.
    """

    @pytest.mark.asyncio
    @pytest.mark.parametrize('update_state_callback', [
        update_agent_director_state,
        update_welcome_agent_state,
        update_explore_experiences_director_state,
        update_conversation_memory_manager_state,
        update_collect_experience_state,
        update_skills_explorer_agent_state
    ], ids=[
        "updated_agent_director_state",
        "updated_welcome_agent_state",
        "updated_explore_experiences_director_state",
        "updated_conversation_memory_manager_state",
        "updated_collect_experience_state",
        "updated_skills_explorer_agent_state"
    ])
    async def test_database_application_state_roundtrip(self, update_state_callback, database_application_state_store):
        # (1) Initialize state in Memory-> (2) Save state in DB -> (3) Read state from DB ->
        # (4) Update state In Memory-> (5) Save state in DB -> (6) Read state from DB

        # (1) Initial state
        # GIVEN some initial application state
        given_state_id = generate_new_session_id()
        given_initial_application_state = ApplicationState.new_state(session_id=given_state_id)
        given_initial_application_state_model_dump = given_initial_application_state.model_dump()
        # (2) Save state from step (1) in DB
        # WHEN that initial state is saved in the database, the state is saved successfully
        await database_application_state_store.save_state(given_initial_application_state)

        # (3) Read state from DB
        # AND WHEN the state is read back from the database
        actual_fetched_state = await database_application_state_store.get_state(given_state_id)
        # make sure we make model dump to get a snapshot of the state, as the state object is mutable
        actual_fetched_state_model_dump = actual_fetched_state.model_dump()
        # THEN the state from step (3) is the same as the initial state from step (1)
        assert given_initial_application_state_model_dump == actual_fetched_state_model_dump

        # (4) Update the state from step (3) in memory
        # AND WHEN the newly retrieved state is updated in memory,
        # update is updating the state object in memory
        update_state_callback(application_state=actual_fetched_state)
        # make sure we make model dump to get a snapshot of the state, as the state object is mutable
        updated_actual_fetched_state_model_dump = actual_fetched_state.model_dump()
        # (5) Save the state updated in step (4) in the DB
        # AND saved again in the database, the state is saved successfully
        await database_application_state_store.save_state(actual_fetched_state)

        # (6) Read state from DB
        # AND WHEN the state read from the database
        newly_actual_fetched_state = await database_application_state_store.get_state(given_state_id)
        # THEN the state from (6) is the same as the one updated in memory in step (4)
        assert updated_actual_fetched_state_model_dump == newly_actual_fetched_state.model_dump()

    @pytest.mark.asyncio
    async def test_init_state(self, database_application_state_store):
        # GIVEN a session_id that does not exist in the database
        given_session_id = 1234
        # WHEN the Default is called
        given_actual = await database_application_state_store.get_state(given_session_id)
        # THEN the returned state is None
        assert given_actual is None

    @pytest.mark.asyncio
    async def test_get_state_for_all_sessions(self, database_application_state_store):
        # GIVEN multiple application states saved in the database
        given_session_ids = [generate_new_session_id() for _ in range(3)]
        given_states = []

        for session_id in given_session_ids:
            # Create a state with unique data
            state = ApplicationState.new_state(session_id=session_id)
            # Update all state components to have unique data
            update_agent_director_state(state)
            update_welcome_agent_state(state)
            update_explore_experiences_director_state(state)
            update_conversation_memory_manager_state(state)
            update_collect_experience_state(state)
            update_skills_explorer_agent_state(state)

            given_states.append(state)
            # Save the state
            await database_application_state_store.save_state(state)

        # WHEN get_state_for_all_sessions is called
        actual_state_ids = []
        async for state_id in database_application_state_store.get_all_session_ids():
            actual_state_ids.append(state_id)

        # THEN all saved states are retrieved
        assert len(actual_state_ids) == len(given_states)

        # AND each retrieved state matches its corresponding saved state
        # Sort both lists by session_id to ensure a consistent comparison
        given_session_ids.sort()
        actual_state_ids.sort()

        assert given_session_ids == actual_state_ids

    @pytest.mark.asyncio
    async def test_delete_state(self, database_application_state_store):
        # GIVEN a session_id that exists in the database
        given_session_id = generate_new_session_id()
        # Create a state with unique data
        state = get_test_application_state(given_session_id)

        # Save the state
        await database_application_state_store.save_state(state)

        # WHEN delete_state is called
        await database_application_state_store.delete_state(given_session_id)

        # THEN the state is deleted from the database
        actual_fetched_state = await database_application_state_store.get_state(given_session_id)
        assert actual_fetched_state is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("collection_name", [
        Collections.AGENT_DIRECTOR_STATE,
        Collections.WELCOME_AGENT_STATE,
        Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
        Collections.CONVERSATION_MEMORY_MANAGER_STATE,
        Collections.COLLECT_EXPERIENCE_STATE,
        Collections.SKILLS_EXPLORER_AGENT_STATE,
        Collections.PREFERENCE_ELICITATION_AGENT_STATE,
    ], ids=[
        "agent_director_state",
        "welcome_agent_state",
        "explore_experiences_agent_director_state",
        "conversation_memory_manager_state",
        "collect_experience_state",
        "skills_explorer_agent_state",
        "preference_elicitation_agent_state",
    ])
    async def test_missing_partial_state(self, in_memory_db: AsyncIOMotorDatabase, database_application_state_store: DatabaseApplicationStateStore,
                                         collection_name: str,
                                         caplog: pytest.LogCaptureFixture):
        with caplog.at_level(logging.WARNING):
            guard_caplog(database_application_state_store._logger, caplog)

            # GIVEN a session_id that exists in the database with a full state saved
            given_session_id = generate_new_session_id()
            given_saved_state = get_test_application_state(given_session_id)
            await database_application_state_store.save_state(given_saved_state)

            # AND a snapshot of every surviving collection's document
            given_surviving_docs: dict[str, dict] = {}
            for name in [
                Collections.AGENT_DIRECTOR_STATE,
                Collections.WELCOME_AGENT_STATE,
                Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
                Collections.CONVERSATION_MEMORY_MANAGER_STATE,
                Collections.COLLECT_EXPERIENCE_STATE,
                Collections.SKILLS_EXPLORER_AGENT_STATE,
                Collections.PREFERENCE_ELICITATION_AGENT_STATE,
            ]:
                if name == collection_name:
                    continue
                doc = await in_memory_db.get_collection(name).find_one(
                    {"session_id": given_session_id}, {"_id": False}
                )
                assert doc is not None
                given_surviving_docs[name] = doc

            # AND the document for one collection is removed (partial-state shape)
            await in_memory_db.get_collection(collection_name).delete_one({"session_id": given_session_id})

            # WHEN getting the state for that session_id
            actual_fetched_state = await database_application_state_store.get_state(given_session_id)

            # THEN a healed state is returned
            assert actual_fetched_state is not None
            assert actual_fetched_state.session_id == given_session_id

            # AND every state part carries the correct session_id
            for actual_part in [
                actual_fetched_state.agent_director_state,
                actual_fetched_state.welcome_agent_state,
                actual_fetched_state.explore_experiences_director_state,
                actual_fetched_state.conversation_memory_manager_state,
                actual_fetched_state.collect_experience_state,
                actual_fetched_state.skills_explorer_agent_state,
                actual_fetched_state.preference_elicitation_agent_state,
            ]:
                assert actual_part.session_id == given_session_id

            # AND the partial-state error is logged
            error_records = [r for r in caplog.records if r.levelname == "ERROR"
                             and r.message.startswith("Missing critical application state part(s)")]
            assert len(error_records) == 1
            assert error_records[0].message == (
                f"Missing critical application state part(s) for session ID {given_session_id}. "
                f"Missing part(s): ['{collection_name}']"
            )

            # AND a distinct healing log is emitted
            heal_records = [r for r in caplog.records if r.levelname == "WARNING"
                            and r.message.startswith("Healing partial application state")]
            assert len(heal_records) == 1
            assert heal_records[0].message == (
                f"Healing partial application state for session ID {given_session_id}. "
                f"Filled with defaults: ['{collection_name}']"
            )

            # AND the previously-missing collection is refilled
            actual_refilled_doc = await in_memory_db.get_collection(collection_name).find_one(
                {"session_id": given_session_id}, {"_id": False}
            )
            assert actual_refilled_doc is not None
            assert actual_refilled_doc["session_id"] == given_session_id

            # AND the surviving collections' documents are not overwritten
            for name, given_doc in given_surviving_docs.items():
                actual_doc = await in_memory_db.get_collection(name).find_one(
                    {"session_id": given_session_id}, {"_id": False}
                )
                assert actual_doc is not None
                assert actual_doc["session_id"] == given_doc["session_id"]
                for field_name, given_value in given_doc.items():
                    # explored_experiences is populated by the upgrade path; skip to avoid flakes.
                    if field_name == "explored_experiences":
                        continue
                    assert actual_doc.get(field_name) == given_value, (
                        f"Field '{field_name}' on surviving collection '{name}' was overwritten: "
                        f"given={given_value!r}, after_heal={actual_doc.get(field_name)!r}"
                    )

    @pytest.mark.asyncio
    async def test_multiple_missing_parts_are_healed_together(self,
                                                              in_memory_db: AsyncIOMotorDatabase,
                                                              database_application_state_store: DatabaseApplicationStateStore,
                                                              caplog: pytest.LogCaptureFixture):
        with caplog.at_level(logging.WARNING):
            guard_caplog(database_application_state_store._logger, caplog)

            # GIVEN a session with a full state saved
            given_session_id = generate_new_session_id()
            given_saved_state = get_test_application_state(given_session_id)
            await database_application_state_store.save_state(given_saved_state)

            # AND three critical collections are deleted
            given_deleted_collections = [
                Collections.COLLECT_EXPERIENCE_STATE,
                Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
                Collections.PREFERENCE_ELICITATION_AGENT_STATE,
            ]
            for name in given_deleted_collections:
                await in_memory_db.get_collection(name).delete_one({"session_id": given_session_id})

            # WHEN getting the state for that session_id
            actual_fetched_state = await database_application_state_store.get_state(given_session_id)

            # THEN a healed state is returned
            assert actual_fetched_state is not None
            assert actual_fetched_state.session_id == given_session_id

            # AND all three previously-missing collections are refilled
            for name in given_deleted_collections:
                actual_doc = await in_memory_db.get_collection(name).find_one(
                    {"session_id": given_session_id}, {"_id": False}
                )
                assert actual_doc is not None, f"Collection {name} was not refilled"

    @pytest.mark.asyncio
    async def test_save_failure_during_heal_does_not_demote_return_to_none(self,
                                                                           in_memory_db: AsyncIOMotorDatabase,
                                                                           database_application_state_store: DatabaseApplicationStateStore,
                                                                           caplog: pytest.LogCaptureFixture,
                                                                           mocker):
        with caplog.at_level(logging.WARNING):
            guard_caplog(database_application_state_store._logger, caplog)

            # GIVEN a session with a full state saved
            given_session_id = generate_new_session_id()
            given_saved_state = get_test_application_state(given_session_id)
            await database_application_state_store.save_state(given_saved_state)

            # AND one critical collection has been deleted
            await in_memory_db.get_collection(Collections.COLLECT_EXPERIENCE_STATE).delete_one(
                {"session_id": given_session_id}
            )

            # AND save_state will fail
            mocker.patch.object(
                database_application_state_store,
                "save_state",
                side_effect=RuntimeError("simulated transient mongo failure during heal"),
            )

            # WHEN getting the state for that session_id
            actual_fetched_state = await database_application_state_store.get_state(given_session_id)

            # THEN the in-memory healed state is still returned
            assert actual_fetched_state is not None
            assert actual_fetched_state.session_id == given_session_id

            # AND the failure is logged as a warning
            failure_records = [r for r in caplog.records if r.levelname == "WARNING"
                               and r.message.startswith("Healed partial application state in memory")]
            assert len(failure_records) == 1

    @pytest.mark.asyncio
    async def test_a_session_with_a_conversation_flow_round_trips(self,
                                                                   database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a session that runs a conversation flow and has collected one experience
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_state.conversation_flow_state.experiences.append(
            ConversationFlowExperience(experience_id="exp_0",
                              title="Washing cars at a garage",
                              experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
                              responsibilities=["I cleaned the seats"],
                              questions_and_answers=[("What work have you done?", "I washed cars")]))
        given_state.conversation_flow_state.turn_tracking.questions_used = 3

        # WHEN the state is saved and read back
        await database_application_state_store.save_state(given_state)
        actual_state = await database_application_state_store.get_state(given_session_id)

        # THEN expect the harness state to come back as it was saved
        assert actual_state.conversation_flow_state == given_state.conversation_flow_state
        assert actual_state.agent_director_state.conversation_flow_id == A_CONVERSATION_FLOW_ID

    @pytest.mark.asyncio
    async def test_a_legacy_session_with_no_conversation_flow_document_loads(self,
                                                                    in_memory_db: AsyncIOMotorDatabase,
                                                                    database_application_state_store: DatabaseApplicationStateStore,
                                                                    caplog: pytest.LogCaptureFixture):
        with caplog.at_level(logging.WARNING):
            guard_caplog(database_application_state_store._logger, caplog)

            # GIVEN a session that runs no conversation flow, as every session saved before the harness existed
            given_session_id = generate_new_session_id()
            given_state = get_test_application_state(given_session_id)
            await database_application_state_store.save_state(given_state)

            # WHEN the state is read back
            actual_state = await database_application_state_store.get_state(given_session_id)

            # THEN expect it to load with no harness state, and nothing to be reported as missing
            assert actual_state is not None
            assert actual_state.conversation_flow_state is None
            assert await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one(
                {"session_id": given_session_id}) is None
            assert not [record for record in caplog.records
                        if record.message.startswith("Missing critical application state part(s)")]

    @pytest.mark.asyncio
    async def test_deleting_a_session_deletes_its_flow_state(self,
                                                                 in_memory_db: AsyncIOMotorDatabase,
                                                                 database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved session that runs a conversation flow
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        await database_application_state_store.save_state(given_state)
        assert await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one(
            {"session_id": given_session_id}) is not None

        # WHEN the session is deleted
        await database_application_state_store.delete_state(given_session_id)

        # THEN expect its harness document to be gone too
        assert await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one(
            {"session_id": given_session_id}) is None

    @pytest.mark.asyncio
    async def test_save_state_does_not_overwrite_existing_conversation_flow_state(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN an existing conversation flow session in the store
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        await database_application_state_store.save_state(given_state)

        # WHEN save_state is called again with a mutated conversation_flow_state and a mutated legacy state
        given_state.conversation_flow_state.turn_tracking.questions_used = 99
        given_state.agent_director_state.current_phase = AgentDirectorConversationPhase.COUNSELING
        await database_application_state_store.save_state(given_state)

        # THEN expect the legacy state to be overwritten
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.agent_director_state.current_phase == AgentDirectorConversationPhase.COUNSELING
        # AND expect conversation_flow_state NOT to have been overwritten by save_state ($setOnInsert only)
        assert actual_state.conversation_flow_state.turn_tracking.questions_used == 0

    @pytest.mark.asyncio
    async def test_update_state_preserves_concurrent_turn_and_background_skill_updates(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved conversation flow session with one experience
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            responsibilities=["Cleaned seats"],
            skill_linking_status="PENDING",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await database_application_state_store.save_state(given_state)

        # WHEN a turn snapshots state before running, background linking writes skills concurrently,
        # and then the turn applies its diff
        given_flow_before = given_state.conversation_flow_state.snapshot()
        given_skill = SkillEntity(
            id="s1", UUID="u1", preferredLabel="wash vehicles", altLabels=[], description="",
            score=0.9, skillType="skill/competence",
        )
        given_bg_time = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update(given_exp.uuid, top_skills=[given_skill], remaining_skills=[],
                                  normalized_title="Car Washer", updated_at=given_bg_time)],
        )

        # Turn mutates responsibilities and questions_used on its pre-linking snapshot
        given_state.conversation_flow_state.turn_tracking.questions_used = 2
        given_state.conversation_flow_state.experiences[0].responsibilities.append("Vacuumed carpets")
        given_turn_time = datetime(2026, 12, 24, 12, 1, tzinfo=timezone.utc)
        given_turn_update = diff_flow_state(given_flow_before, given_state.conversation_flow_state,
                                            updated_at=given_turn_time)
        assert given_turn_update is not None
        await database_application_state_store.update_state(given_session_id, [given_turn_update])

        # THEN expect BOTH the turn's changes AND the background-linked skills to be preserved
        actual_state = await database_application_state_store.get_state(given_session_id)
        actual_flow = actual_state.conversation_flow_state
        assert actual_flow.turn_tracking.questions_used == 2
        assert actual_flow.experiences[0].responsibilities == ["Cleaned seats", "Vacuumed carpets"]
        assert actual_flow.experiences[0].skills_linked is True
        assert actual_flow.experiences[0].normalized_title == "Car Washer"
        assert [s.preferredLabel for s in actual_flow.experiences[0].top_skills] == ["wash vehicles"]
        assert actual_flow.created_at == given_state.conversation_flow_state.created_at
        assert actual_flow.updated_at == given_turn_time

    @pytest.mark.asyncio
    async def test_an_edit_of_an_experience_an_overlapping_turn_merged_away_is_rejected(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved session with two experiences
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_before = given_state.conversation_flow_state
        for title in ("Cook", "Chef"):
            given_before.experiences.append(ConversationFlowExperience(
                experience_id=next_experience_id(given_before), title=title,
                experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT"))
        await database_application_state_store.save_state(given_state)
        # AND two turns that started from it: one merges the second experience away, the other edits it
        given_merging, given_editing = given_before.snapshot(), given_before.snapshot()
        given_merging.experiences.pop()
        given_editing.experiences[1].depth_questions_asked = 1

        # WHEN both are saved
        await database_application_state_store.update_state(
            given_session_id, [diff_flow_state(given_before, given_merging)])
        # THEN expect the second one to be rejected
        with pytest.raises(StateConflictError):
            await database_application_state_store.update_state(
                given_session_id, [diff_flow_state(given_before, given_editing)])

        # AND expect the session to still load, with the merge kept
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state is not None
        assert [exp.title for exp in actual_state.conversation_flow_state.experiences] == ["Cook"]

    @pytest.mark.asyncio
    async def test_overlapping_turns_that_both_add_an_experience_keep_one(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN two turns that started from the same saved state and both add an experience
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        await database_application_state_store.save_state(given_state)
        given_before = given_state.conversation_flow_state
        given_updates = []
        for _ in range(2):
            given_after = given_before.snapshot()
            given_after.experiences.append(ConversationFlowExperience(
                experience_id=next_experience_id(given_after), title="Cook",
                experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT"))
            given_updates.append(diff_flow_state(given_before, given_after))

        # WHEN both are saved at the same time
        actual_results = await asyncio.gather(
            *(database_application_state_store.update_state(given_session_id, [update]) for update in given_updates),
            return_exceptions=True)

        # THEN expect one to succeed and one to be rejected
        assert [result for result in actual_results if not isinstance(result, BaseException)] == [[True]]
        assert [type(result) for result in actual_results if isinstance(result, BaseException)] == [StateConflictError]
        # AND expect one experience
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert [exp.experience_id for exp in actual_state.conversation_flow_state.experiences] == ["exp_0"]

    @pytest.mark.asyncio
    async def test_a_turn_is_saved_over_a_document_without_a_revision(
            self,
            in_memory_db,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a session saved before flow states had a revision
        given_session_id = generate_new_session_id()
        await database_application_state_store.save_state(
            ApplicationState.new_state(session_id=given_session_id, conversation_flow_id=A_CONVERSATION_FLOW_ID))
        await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).update_one(
            {"session_id": given_session_id}, {"$unset": {"turn_revision": ""}})

        # WHEN a turn loads and saves it
        given_before = (await database_application_state_store.get_state(given_session_id)).conversation_flow_state
        given_after = given_before.snapshot()
        given_after.turn_tracking.questions_used = 1
        await database_application_state_store.update_state(
            given_session_id, [diff_flow_state(given_before, given_after)])

        # THEN expect the turn to be saved, and the document to have a revision from now on
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.turn_tracking.questions_used == 1
        assert actual_state.conversation_flow_state.turn_revision == 1

    @pytest.mark.asyncio
    async def test_update_state_does_not_clobber_already_linked_skills(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved experience that was already linked (e.g. by a closing turn)
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_closing_skill = SkillEntity(
            id="s_close", UUID="u_close", preferredLabel="closing skill", altLabels=[], description="",
            score=0.95, skillType="skill/competence",
        )
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            skill_linking_status="LINKED",
            top_skills=[given_closing_skill],
            normalized_title="Closing Title",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await database_application_state_store.save_state(given_state)

        # WHEN a slower background linked_skills_update arrives afterwards
        given_stale_skill = SkillEntity(
            id="s_stale", UUID="u_stale", preferredLabel="stale skill", altLabels=[], description="",
            score=0.8, skillType="skill/competence",
        )
        await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update(given_exp.uuid, top_skills=[given_stale_skill], remaining_skills=[],
                                  normalized_title="Stale Title")],
        )

        # THEN expect the already-linked closing-turn skills to remain intact
        actual_state = await database_application_state_store.get_state(given_session_id)
        actual_exp = actual_state.conversation_flow_state.experiences[0]
        assert [s.preferredLabel for s in actual_exp.top_skills] == ["closing skill"]
        assert actual_exp.normalized_title == "Closing Title"

    @pytest.mark.asyncio
    async def test_update_state_rejects_unknown_collection_and_session_id_override(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a session ID
        given_session_id = generate_new_session_id()

        # WHEN update_state is called with an unknown collection
        # THEN expect ValueError
        with pytest.raises(ValueError, match="Unknown state collection"):
            await database_application_state_store.update_state(
                given_session_id,
                [StateUpdate(collection="nonexistent_collection", set_fields={"foo": "bar"})],
            )

        # WHEN update_state is called with session_id in filter_conditions
        # THEN expect ValueError
        with pytest.raises(ValueError, match="session_id"):
            await database_application_state_store.update_state(
                given_session_id,
                [StateUpdate(collection=Collections.CONVERSATION_FLOW_STATE,
                             set_fields={"finished": True},
                             filter_conditions={"session_id": 999})],
            )

    @pytest.mark.asyncio
    async def test_update_state_ignores_linked_skills_when_experience_was_removed(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved conversation flow session with no experiences
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        await database_application_state_store.save_state(given_state)

        # WHEN a late background skill update arrives for a removed/merged experience uuid
        await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update("missing-uuid", top_skills=[], remaining_skills=[], normalized_title="Ghost")],
        )

        # THEN expect the experience NOT to be resurrected
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences == []

    @pytest.mark.asyncio
    async def test_get_state_auto_upgrades_legacy_list_shaped_flow_experiences(
            self,
            in_memory_db: AsyncIOMotorDatabase,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a pre-existing conversation_flow_state document whose experiences is still stored as a list
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Selling tomatoes",
            experience_type="SELF_EMPLOYMENT",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await database_application_state_store.save_state(given_state)
        # Overwrite experiences in MongoDB to simulate the legacy list format
        await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).update_one(
            {"session_id": given_session_id},
            {"$set": {"experiences": [given_exp.model_dump()]}},
        )

        # WHEN get_state reads the session
        actual_state = await database_application_state_store.get_state(given_session_id)

        # THEN expect the experience to load and the MongoDB document to be upgraded to a uuid-keyed dict
        assert len(actual_state.conversation_flow_state.experiences) == 1
        actual_raw_doc = await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one(
            {"session_id": given_session_id}
        )
        assert isinstance(actual_raw_doc["experiences"], dict)
        assert given_exp.uuid in actual_raw_doc["experiences"]

        # AND expect subsequent dot-path update_state() calls to succeed
        await database_application_state_store.update_state(
            given_session_id,
            [StateUpdate(collection=Collections.CONVERSATION_FLOW_STATE,
                         set_fields={f"experiences.{given_exp.uuid}.skill_linking_status": "LINKED"})],
        )
        actual_reloaded = await database_application_state_store.get_state(given_session_id)
        assert actual_reloaded.conversation_flow_state.experiences[0].skills_linked is True

    @pytest.mark.asyncio
    async def test_update_state_enforces_skill_linking_lease_in_mongodb(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved conversation flow session with one PENDING experience
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            skill_linking_status="PENDING",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await database_application_state_store.save_state(given_state)

        # WHEN a worker claims the lease when none is held
        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        actual_claimed = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t0,
                stale_before=given_t0 - timedelta(seconds=LINKING_LEASE_SECONDS),
            )],
        )
        # THEN the claim succeeds and the lease is recorded
        assert actual_claimed == [True]
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences[0].linking_started_at == given_t0

        # WHEN a second worker tries to claim while the lease is still active
        given_t1 = given_t0 + timedelta(seconds=30)
        actual_reclaimed_active = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_attempts=1,
            )],
        )
        # THEN the claim is rejected and the existing lease is preserved
        assert actual_reclaimed_active == [False]
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences[0].linking_started_at == given_t0

        # WHEN the lease expires and another worker reclaims it
        given_t2 = given_t0 + timedelta(seconds=LINKING_LEASE_SECONDS + 5)
        actual_reclaimed_stale = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t2,
                stale_before=given_t2 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_attempts=1,
            )],
        )
        # THEN the claim succeeds and the new lease takes effect
        assert actual_reclaimed_stale == [True]
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences[0].linking_started_at == given_t2

        # WHEN the original worker tries to release its old lease
        actual_released_wrong = await database_application_state_store.update_state(
            given_session_id,
            [release_skill_linking_update(given_exp.uuid, started_at=given_t0)],
        )
        # THEN it is a no-op and the active lease remains
        assert actual_released_wrong == [False]
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences[0].linking_started_at == given_t2

        # WHEN the current lease holder releases its lease
        actual_released = await database_application_state_store.update_state(
            given_session_id,
            [release_skill_linking_update(given_exp.uuid, started_at=given_t2)],
        )
        # THEN the lease is cleared
        assert actual_released == [True]
        actual_state = await database_application_state_store.get_state(given_session_id)
        assert actual_state.conversation_flow_state.experiences[0].linking_started_at is None

    @pytest.mark.asyncio
    async def test_update_state_stores_user_edits_that_a_running_turn_does_not_overwrite_in_mongodb(
            self,
            database_application_state_store: DatabaseApplicationStateStore,
    ):
        # GIVEN a session with one experience, stored in MongoDB
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_experience = ConversationFlowExperience(
            experience_id=next_experience_id(given_state.conversation_flow_state),
            title="Washing cars", experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT")
        given_state.conversation_flow_state.experiences = [given_experience]
        await database_application_state_store.save_state(given_state)
        # AND a turn that loaded it before the person edited the experience
        given_flow_state_before = (await database_application_state_store.get_state(given_session_id)).conversation_flow_state
        given_flow_state_after = given_flow_state_before.snapshot()
        given_flow_state_after.experiences[0].responsibilities = ["I cleaned the seats"]

        # WHEN the edit is stored, and then the turn is saved
        given_user_edits = {"experience_title": "Car detailer", "timeline": {"start": "2019", "end": None}}
        actual_edited = await database_application_state_store.update_state(
            given_session_id, [user_edits_update(given_experience.uuid, given_user_edits)])
        actual_turn_saved = await database_application_state_store.update_state(
            given_session_id, [diff_flow_state(given_flow_state_before, given_flow_state_after)])

        # THEN expect both to be applied and stored
        assert actual_edited == [True]
        assert actual_turn_saved == [True]
        actual_state = await database_application_state_store.get_state(given_session_id)
        actual_experience = actual_state.conversation_flow_state.experiences[0]
        assert actual_experience.user_edits == given_user_edits
        assert actual_experience.responsibilities == ["I cleaned the seats"]

        # AND WHEN an experience that is not recorded is edited
        actual_unknown_edited = await database_application_state_store.update_state(
            given_session_id, [user_edits_update(str(uuid4()), given_user_edits)])

        # THEN expect nothing to be stored
        assert actual_unknown_edited == [False]

    @pytest.mark.asyncio
    async def test_update_state_pushes_linked_skills_to_explore_state_without_duplicates_in_mongodb(
            self,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved session with an experience in LINKING_RANKING and an empty explored_experiences list
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id)
        given_entity = ExperienceEntity(
            uuid="exp-uuid-mongo-push",
            experience_title="Washing cars",
            work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
            responsibilities=ResponsibilitiesData(responsibilities=["Cleaned seats"]),
        )
        given_state.explore_experiences_director_state.experiences_state[given_entity.uuid] = ExperienceState(
            dive_in_phase=DiveInPhase.LINKING_RANKING,
            experience=given_entity,
        )
        given_state.explore_experiences_director_state.explored_experiences = []
        await database_application_state_store.save_state(given_state)

        given_skill = SkillEntity(
            id="s1", UUID="u1", preferredLabel="wash vehicles", altLabels=[], description="",
            score=0.9, skillType="skill/competence",
        )
        given_linked_entity = given_entity.model_copy(update={
            "normalized_experience_title": "Car Washer",
            "top_skills": [given_skill],
        })
        given_updates = linked_skills_explore_state_updates(
            given_linked_entity, editable=get_editable_experience(given_linked_entity))

        # WHEN the updates are applied twice in MongoDB
        actual_first = await database_application_state_store.update_state(given_session_id, given_updates)
        actual_second = await database_application_state_store.update_state(given_session_id, given_updates)

        # THEN the first run updates experiences_state and pushes into explored_experiences
        assert actual_first == [True, True]
        # AND the second run skips the duplicate push
        assert actual_second == [True, False]
        actual_state = await database_application_state_store.get_state(given_session_id)
        actual_exp_state = actual_state.explore_experiences_director_state.experiences_state[given_entity.uuid]
        assert actual_exp_state.dive_in_phase == DiveInPhase.PROCESSED
        assert actual_exp_state.experience.normalized_experience_title == "Car Washer"
        assert [s.preferredLabel for s in actual_exp_state.experience.top_skills] == ["wash vehicles"]
        assert len(actual_state.explore_experiences_director_state.explored_experiences) == 1
        actual_explored = actual_state.explore_experiences_director_state.explored_experiences[0]
        assert actual_explored.uuid == given_entity.uuid
        assert [s.preferredLabel for _, s in actual_explored.top_skills] == ["wash vehicles"]

    @pytest.mark.asyncio
    async def test_update_state_fences_linked_skills_by_started_at_and_input_version_in_mongodb(
            self,
            in_memory_db: AsyncIOMotorDatabase,
            database_application_state_store: DatabaseApplicationStateStore):
        # GIVEN a saved session with a PENDING experience whose stored doc omits linking_input_version (legacy shape)
        given_session_id = generate_new_session_id()
        given_state = ApplicationState.new_state(session_id=given_session_id,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_exp = ConversationFlowExperience(
            experience_id="exp_0",
            title="Washing cars",
            experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
            skill_linking_status="PENDING",
        )
        given_state.conversation_flow_state.experiences.append(given_exp)
        await database_application_state_store.save_state(given_state)
        await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).update_one(
            {"session_id": given_session_id},
            {"$unset": {f"experiences.{given_exp.uuid}.linking_input_version": ""}},
        )

        # WHEN a worker claims with expected_input_version=0
        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_t1 = given_t0 + timedelta(seconds=LINKING_LEASE_SECONDS + 5)
        actual_claimed = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t0,
                stale_before=given_t0 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=0,
            )],
        )
        assert actual_claimed == [True]

        # AND a successor reclaims after expiry
        actual_reclaimed = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=0,
                expected_attempts=1,
            )],
        )
        assert actual_reclaimed == [True]

        # THEN the superseded worker cannot commit with its stale started_at
        actual_stale_commit = await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update(
                given_exp.uuid,
                top_skills=[],
                remaining_skills=[],
                normalized_title="Stale",
                started_at=given_t0,
                expected_input_version=0,
            )],
        )
        assert actual_stale_commit == [False]

        # WHEN a turn bumps linking_input_version to 1
        turn_before = (await database_application_state_store.get_state(given_session_id)).conversation_flow_state
        turn_after = turn_before.snapshot()
        turn_after.experiences[0].title = "Detailer"
        await database_application_state_store.update_state(
            given_session_id,
            [diff_flow_state(turn_before, turn_after)],
        )

        # THEN a commit expecting version 0 is rejected, while version 1 succeeds after claiming
        actual_wrong_version = await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update(
                given_exp.uuid,
                top_skills=[],
                remaining_skills=[],
                normalized_title="Wrong Version",
                started_at=given_t1,
                expected_input_version=0,
            )],
        )
        assert actual_wrong_version == [False]
        actual_reclaim_v1 = await database_application_state_store.update_state(
            given_session_id,
            [claim_skill_linking_update(
                given_exp.uuid,
                started_at=given_t1,
                stale_before=given_t1 - timedelta(seconds=LINKING_LEASE_SECONDS),
                expected_input_version=1,
            )],
        )
        assert actual_reclaim_v1 == [True]
        actual_commit_v1 = await database_application_state_store.update_state(
            given_session_id,
            [linked_skills_update(
                given_exp.uuid,
                top_skills=[],
                remaining_skills=[],
                normalized_title="Detailer",
                started_at=given_t1,
                expected_input_version=1,
            )],
        )
        assert actual_commit_v1 == [True]
