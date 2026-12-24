import pytest
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

from app.agent.agent_types import AgentType
from app.server_dependencies.database_collections import Collections
from conftest import random_db_name
from scripts.migrations.migrate_harness_to_conversation_flow import (
    OLD_AGENT_TYPE_VALUE,
    OLD_LINKED_SKILLS_COLLECTION,
    OLD_STATE_COLLECTION,
    migrate_database,
)


@pytest.fixture(name="in_memory_db", scope="function")
def _in_memory_db_fixture(in_memory_mongo_server) -> AsyncIOMotorDatabase:
    """Create an isolated in-memory MongoDB database per test."""
    return AsyncIOMotorClient(
        in_memory_mongo_server.connection_string,
        tlsAllowInvalidCertificates=True,
    ).get_database(random_db_name())


class TestMigrateHarnessToConversationFlow:
    """Tests for the harness -> conversation_flow MongoDB migration."""

    @pytest.mark.asyncio
    async def test_renames_collections_and_updates_agent_type_values(self, in_memory_db: AsyncIOMotorDatabase):
        """Renames legacy collections, updates FlowHarnessAgent values, and is idempotent."""
        # GIVEN legacy harness collections and documents referencing FlowHarnessAgent
        await in_memory_db.get_collection(OLD_STATE_COLLECTION).insert_one({"session_id": 101, "finished": False})
        await in_memory_db.get_collection(OLD_LINKED_SKILLS_COLLECTION).insert_one(
            {"session_id": 101, "experience_id": "exp_1", "top_skills": []}
        )
        await in_memory_db.get_collection(Collections.AGENT_DIRECTOR_STATE).insert_many([
            {"session_id": 101, "last_routed_agent": OLD_AGENT_TYPE_VALUE},
            {"session_id": 102, "last_routed_agent": AgentType.WELCOME_AGENT.value},
        ])
        await in_memory_db.get_collection(Collections.CONVERSATION_MEMORY_MANAGER_STATE).insert_one({
            "session_id": 101,
            "all_history": {
                "turns": [
                    {"index": 0, "output": {"agent_type": OLD_AGENT_TYPE_VALUE}},
                    {"index": 1, "output": {"agent_type": AgentType.FAREWELL_AGENT.value}},
                ]
            },
            "unsummarized_history": {
                "turns": [{"index": 0, "output": {"agent_type": OLD_AGENT_TYPE_VALUE}}]
            },
            "to_be_summarized_history": {
                "turns": [{"index": 0, "output": {"agent_type": OLD_AGENT_TYPE_VALUE}}]
            },
            "summary": "",
        })

        # WHEN the migration runs with apply=True
        actual_summary = await migrate_database(in_memory_db, apply=True)

        # THEN both collections are renamed and old ones are gone
        actual_collections = set(await in_memory_db.list_collection_names())
        assert OLD_STATE_COLLECTION not in actual_collections
        assert OLD_LINKED_SKILLS_COLLECTION not in actual_collections
        assert Collections.CONVERSATION_FLOW_STATE in actual_collections
        assert Collections.CONVERSATION_FLOW_LINKED_SKILLS in actual_collections
        assert actual_summary.state_collection_action == "renamed"
        assert actual_summary.state_docs_migrated == 1
        assert actual_summary.linked_skills_collection_action == "renamed"
        assert actual_summary.linked_skills_docs_migrated == 1

        # AND documents are preserved in the new collections
        assert await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one({"session_id": 101})
        assert await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_LINKED_SKILLS).find_one(
            {"session_id": 101, "experience_id": "exp_1"}
        )

        # AND FlowHarnessAgent is updated to ConversationFlowAgent without touching other agents
        assert actual_summary.director_docs_updated == 1
        director_101 = await in_memory_db.get_collection(Collections.AGENT_DIRECTOR_STATE).find_one({"session_id": 101})
        director_102 = await in_memory_db.get_collection(Collections.AGENT_DIRECTOR_STATE).find_one({"session_id": 102})
        assert director_101["last_routed_agent"] == AgentType.CONVERSATION_FLOW_AGENT.value
        assert director_102["last_routed_agent"] == AgentType.WELCOME_AGENT.value

        assert actual_summary.memory_docs_updated == 1
        memory_101 = await in_memory_db.get_collection(Collections.CONVERSATION_MEMORY_MANAGER_STATE).find_one(
            {"session_id": 101}
        )
        assert memory_101["all_history"]["turns"][0]["output"]["agent_type"] == AgentType.CONVERSATION_FLOW_AGENT.value
        assert memory_101["all_history"]["turns"][1]["output"]["agent_type"] == AgentType.FAREWELL_AGENT.value
        assert memory_101["unsummarized_history"]["turns"][0]["output"]["agent_type"] == (
            AgentType.CONVERSATION_FLOW_AGENT.value
        )
        assert memory_101["to_be_summarized_history"]["turns"][0]["output"]["agent_type"] == (
            AgentType.CONVERSATION_FLOW_AGENT.value
        )

        # AND re-running the migration is a safe no-op
        second_summary = await migrate_database(in_memory_db, apply=True)
        assert second_summary.state_collection_action == "skipped"
        assert second_summary.linked_skills_collection_action == "skipped"
        assert second_summary.director_docs_updated == 0
        assert second_summary.memory_docs_updated == 0

    @pytest.mark.asyncio
    async def test_dry_run_makes_no_changes(self, in_memory_db: AsyncIOMotorDatabase):
        """Dry-run mode reports planned changes without mutating MongoDB."""
        # GIVEN legacy data in MongoDB
        await in_memory_db.get_collection(OLD_STATE_COLLECTION).insert_one({"session_id": 201})
        await in_memory_db.get_collection(Collections.AGENT_DIRECTOR_STATE).insert_one(
            {"session_id": 201, "last_routed_agent": OLD_AGENT_TYPE_VALUE}
        )

        # WHEN the migration runs in dry-run mode (default)
        actual_summary = await migrate_database(in_memory_db, apply=False)

        # THEN it reports what would change without modifying the database
        assert actual_summary.state_collection_action == "renamed"
        assert actual_summary.state_docs_migrated == 1
        assert actual_summary.director_docs_updated == 1
        actual_collections = set(await in_memory_db.list_collection_names())
        assert OLD_STATE_COLLECTION in actual_collections
        assert Collections.CONVERSATION_FLOW_STATE not in actual_collections
        director = await in_memory_db.get_collection(Collections.AGENT_DIRECTOR_STATE).find_one({"session_id": 201})
        assert director["last_routed_agent"] == OLD_AGENT_TYPE_VALUE

    @pytest.mark.asyncio
    async def test_merges_when_target_collection_already_exists(self, in_memory_db: AsyncIOMotorDatabase):
        """Merges missing documents and drops old collection when the target already exists."""
        # GIVEN both old and new collections exist (e.g. server booted before migration ran)
        await in_memory_db.get_collection(OLD_STATE_COLLECTION).insert_many([
            {"session_id": 301, "source": "old"},
            {"session_id": 302, "source": "old"},
        ])
        await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).insert_one(
            {"session_id": 302, "source": "new"}
        )

        # WHEN the migration runs with apply=True
        actual_summary = await migrate_database(in_memory_db, apply=True)

        # THEN missing docs are copied, existing docs in the new collection are kept, and old collection is dropped
        assert actual_summary.state_collection_action == "merged"
        assert actual_summary.state_docs_migrated == 1
        assert OLD_STATE_COLLECTION not in set(await in_memory_db.list_collection_names())
        doc_301 = await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one({"session_id": 301})
        doc_302 = await in_memory_db.get_collection(Collections.CONVERSATION_FLOW_STATE).find_one({"session_id": 302})
        assert doc_301["source"] == "old"
        assert doc_302["source"] == "new"
