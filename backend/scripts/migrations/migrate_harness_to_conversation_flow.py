#!/usr/bin/env python3
"""
Database migration: rename legacy ``harness_*`` MongoDB collections and ``FLOW_HARNESS_AGENT`` values
to the ``conversation_flow_*`` / ``CONVERSATION_FLOW_AGENT`` names.

What this migration does:
1. Renames ``harness_session_state`` -> ``conversation_flow_state`` (or merges into it if the new
   collection was already created empty on startup, then drops the old collection).
2. Renames ``harness_session_linked_skills`` -> ``conversation_flow_linked_skills`` (same merge
   behaviour if the target collection already exists).
3. Updates ``agent_director_state.last_routed_agent`` from ``"FLOW_HARNESS_AGENT"`` to
   ``"CONVERSATION_FLOW_AGENT"``.
4. Updates ``conversation_memory_manager_state`` turn outputs (``all_history``,
   ``unsummarized_history``, ``to_be_summarized_history``) from ``"FLOW_HARNESS_AGENT"`` to
   ``"CONVERSATION_FLOW_AGENT"``.

Dry-run by default. Pass ``--apply`` to commit changes to MongoDB.

Usage:
    cd backend
    poetry run python scripts/migrations/migrate_harness_to_conversation_flow.py            # dry run
    poetry run python scripts/migrations/migrate_harness_to_conversation_flow.py --apply    # apply
"""
import argparse
import asyncio
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pydantic import ConfigDict
from pydantic_settings import BaseSettings

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(_BACKEND_ROOT / ".env")
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.agent.agent_types import AgentType  # pylint: disable=wrong-import-position
from app.server_dependencies.database_collections import Collections  # pylint: disable=wrong-import-position

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

OLD_STATE_COLLECTION = "harness_session_state"
OLD_LINKED_SKILLS_COLLECTION = "harness_session_linked_skills"
NEW_LINKED_SKILLS_COLLECTION = "conversation_flow_linked_skills"
OLD_AGENT_TYPE_NAME = "FLOW_HARNESS_AGENT"
NEW_AGENT_TYPE_NAME = AgentType.CONVERSATION_FLOW_AGENT.name

_HISTORY_FIELDS = ("all_history", "unsummarized_history", "to_be_summarized_history")


class MigrationSettings(BaseSettings):
    """MongoDB settings loaded from environment / .env."""
    model_config = ConfigDict(extra="ignore")
    application_mongodb_uri: str = ""
    application_database_name: str = ""


@dataclass
class MigrationSummary:
    """Counts of what was (or would be) migrated."""
    state_collection_action: str = "skipped"
    state_docs_migrated: int = 0
    linked_skills_collection_action: str = "skipped"
    linked_skills_docs_migrated: int = 0
    director_docs_updated: int = 0
    memory_docs_updated: int = 0


async def _migrate_collection(
    db: AsyncIOMotorDatabase,
    *,
    old_name: str,
    new_name: str,
    unique_key_fields: tuple[str, ...],
    apply: bool,
) -> tuple[str, int]:
    """Rename ``old_name`` -> ``new_name``, or merge documents if ``new_name`` already exists."""
    existing = set(await db.list_collection_names())
    if old_name not in existing:
        logger.info("Collection %s does not exist; skipping.", old_name)
        return "skipped", 0

    old_coll = db.get_collection(old_name)
    old_count = await old_coll.count_documents({})

    if new_name not in existing:
        if apply:
            await old_coll.rename(new_name)
            logger.info("Renamed collection %s -> %s (%d docs).", old_name, new_name, old_count)
        else:
            logger.info("[DRY RUN] Would rename collection %s -> %s (%d docs).", old_name, new_name, old_count)
        return "renamed", old_count

    # Target already exists (e.g. app booted and created indexes on the new empty collection).
    new_coll = db.get_collection(new_name)
    copied = 0
    async for doc in old_coll.find({}):
        key_filter: dict[str, Any] = {field: doc[field] for field in unique_key_fields if field in doc}
        if not key_filter:
            key_filter = {"_id": doc["_id"]}
        already_present = await new_coll.find_one(key_filter, {"_id": 1})
        if already_present is not None:
            continue
        if apply:
            await new_coll.insert_one(doc)
        copied += 1

    if apply:
        await old_coll.drop()
        logger.info(
            "Merged %d/%d docs from %s -> %s and dropped %s.",
            copied, old_count, old_name, new_name, old_name,
        )
    else:
        logger.info(
            "[DRY RUN] Would merge %d/%d docs from %s -> %s and drop %s.",
            copied, old_count, old_name, new_name, old_name,
        )
    return "merged", copied


async def migrate_database(db: AsyncIOMotorDatabase, *, apply: bool = False) -> MigrationSummary:
    """
    Run the harness -> conversation_flow migration against ``db``.

    :param db: Target MongoDB application database.
    :param apply: When False (default), only logs and counts what would change.
    """
    summary = MigrationSummary()

    summary.state_collection_action, summary.state_docs_migrated = await _migrate_collection(
        db,
        old_name=OLD_STATE_COLLECTION,
        new_name=Collections.CONVERSATION_FLOW_STATE,
        unique_key_fields=("session_id",),
        apply=apply,
    )

    summary.linked_skills_collection_action, summary.linked_skills_docs_migrated = await _migrate_collection(
        db,
        old_name=OLD_LINKED_SKILLS_COLLECTION,
        new_name=NEW_LINKED_SKILLS_COLLECTION,
        unique_key_fields=("session_id", "experience_id"),
        apply=apply,
    )

    # Update agent_director_state.last_routed_agent
    director_coll = db.get_collection(Collections.AGENT_DIRECTOR_STATE)
    director_filter = {"last_routed_agent": OLD_AGENT_TYPE_NAME}
    if apply:
        result = await director_coll.update_many(
            director_filter,
            {"$set": {"last_routed_agent": NEW_AGENT_TYPE_NAME}},
        )
        summary.director_docs_updated = result.modified_count
        logger.info(
            "Updated %d %s documents (last_routed_agent: %s -> %s).",
            summary.director_docs_updated,
            Collections.AGENT_DIRECTOR_STATE,
            OLD_AGENT_TYPE_NAME,
            NEW_AGENT_TYPE_NAME,
        )
    else:
        summary.director_docs_updated = await director_coll.count_documents(director_filter)
        logger.info(
            "[DRY RUN] Would update %d %s documents.",
            summary.director_docs_updated,
            Collections.AGENT_DIRECTOR_STATE,
        )

    # Update conversation_memory_manager_state turn outputs
    memory_coll = db.get_collection(Collections.CONVERSATION_MEMORY_MANAGER_STATE)
    memory_filter = {
        "$or": [{f"{field}.turns.output.agent_type": OLD_AGENT_TYPE_NAME} for field in _HISTORY_FIELDS]
    }
    if apply:
        updated_doc_ids: set[Any] = set()
        for field in _HISTORY_FIELDS:
            field_filter = {f"{field}.turns.output.agent_type": OLD_AGENT_TYPE_NAME}
            async for doc in memory_coll.find(field_filter, {"_id": 1}):
                updated_doc_ids.add(doc["_id"])
            await memory_coll.update_many(
                field_filter,
                {"$set": {f"{field}.turns.$[turn].output.agent_type": NEW_AGENT_TYPE_NAME}},
                array_filters=[{"turn.output.agent_type": OLD_AGENT_TYPE_NAME}],
            )
        summary.memory_docs_updated = len(updated_doc_ids)
        logger.info(
            "Updated %d %s documents (turn output.agent_type: %s -> %s).",
            summary.memory_docs_updated,
            Collections.CONVERSATION_MEMORY_MANAGER_STATE,
            OLD_AGENT_TYPE_NAME,
            NEW_AGENT_TYPE_NAME,
        )
    else:
        summary.memory_docs_updated = await memory_coll.count_documents(memory_filter)
        logger.info(
            "[DRY RUN] Would update %d %s documents.",
            summary.memory_docs_updated,
            Collections.CONVERSATION_MEMORY_MANAGER_STATE,
        )

    return summary


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Migrate harness_* collections and FLOW_HARNESS_AGENT names to conversation_flow_*."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit changes to MongoDB. Without this flag, runs in dry-run mode.",
    )
    parser.add_argument(
        "--mongo-uri",
        default=None,
        help="MongoDB URI (defaults to APPLICATION_MONGODB_URI from environment/.env).",
    )
    parser.add_argument(
        "--db-name",
        default=None,
        help="Database name (defaults to APPLICATION_DATABASE_NAME from environment/.env).",
    )
    return parser.parse_args()


async def _main() -> None:
    args = _parse_args()
    settings = MigrationSettings()
    mongo_uri = args.mongo_uri or settings.application_mongodb_uri
    db_name = args.db_name or settings.application_database_name

    if not mongo_uri or not db_name:
        raise ValueError(
            "MongoDB URI and database name are required "
            "(set APPLICATION_MONGODB_URI and APPLICATION_DATABASE_NAME or pass --mongo-uri / --db-name)."
        )

    client = AsyncIOMotorClient(mongo_uri)
    try:
        db = client.get_database(db_name)
        summary = await migrate_database(db, apply=args.apply)
        logger.info("Migration summary (%s): %s", "APPLIED" if args.apply else "DRY RUN", summary)
    finally:
        client.close()


if __name__ == "__main__":
    asyncio.run(_main())
