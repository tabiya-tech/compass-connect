# pylint: disable=missing-function-docstring,redefined-outer-name  # test names describe each test; pytest fixtures
"""Tests for :class:`LinkedSkillsRepository`, against an in-memory MongoDB with the indexes the app creates."""
import logging
from datetime import datetime, timezone
from typing import Awaitable

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.conversation_flows._test_agent_doubles import a_skill
from app.conversation_flows.linked_skills_repository import LINKED_SKILLS_TTL, LinkedSkills, \
    LinkedSkillsRepository
from app.server_dependencies.database_collections import Collections
from app.server_dependencies.db_dependencies import CompassDBProvider

SESSION_ID = 1
OTHER_SESSION_ID = 2


@pytest.fixture(scope="function")
async def get_db(in_memory_application_database) -> AsyncIOMotorDatabase:
    db = await in_memory_application_database
    await CompassDBProvider.initialize_application_mongo_db(db, logging.getLogger(__name__))
    return db


def _linked(experience_id: str, session_id: int = SESSION_ID, skill: str = "the skill") -> LinkedSkills:
    return LinkedSkills(session_id=session_id, experience_id=experience_id,
                        experience_uuid=f"uuid of {experience_id} in session {session_id}",
                        linked_at=datetime.now(timezone.utc),
                        top_skills=[a_skill(f"top {skill} of {experience_id}")],
                        remaining_skills=[a_skill(f"other {skill} of {experience_id}")],
                        normalized_title=f"Normalized {experience_id}")


@pytest.mark.asyncio
class TestSaveLinked:
    """Tests for saving the skills a link request found."""

    async def test_what_is_saved_is_found_again(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN the skills found for an experience
        repository = LinkedSkillsRepository(await get_db)
        given_linked = _linked("exp_0")

        # WHEN they are saved
        await repository.save_linked(given_linked)

        # THEN expect them to be found, with everything that was saved
        actual = await repository.find_linked(SESSION_ID)
        assert len(actual) == 1
        assert actual[0].experience_id == given_linked.experience_id
        assert actual[0].experience_uuid == given_linked.experience_uuid
        assert actual[0].top_skills == given_linked.top_skills
        assert actual[0].remaining_skills == given_linked.remaining_skills
        assert actual[0].normalized_title == given_linked.normalized_title

    async def test_the_request_that_finishes_last_wins(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN the skills a first link request found for an experience
        repository = LinkedSkillsRepository(await get_db)
        await repository.save_linked(_linked("exp_0", skill="first skill"))
        # AND the skills a second request, started before the first finished, found for it
        given_later = _linked("exp_0", skill="second skill")

        # WHEN the second request saves after the first
        await repository.save_linked(given_later)

        # THEN expect one row for the experience, with the second request's skills
        actual = await repository.find_linked(SESSION_ID)
        assert len(actual) == 1
        assert actual[0].top_skills == given_later.top_skills

    async def test_only_the_rows_of_the_session_are_found(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN rows of two sessions with the same experience ID
        repository = LinkedSkillsRepository(await get_db)
        given_linked = _linked("exp_0")
        await repository.save_linked(given_linked)
        await repository.save_linked(_linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the rows of the first session are found
        actual = await repository.find_linked(SESSION_ID)

        # THEN expect only its own
        assert [row.experience_uuid for row in actual] == [given_linked.experience_uuid]


@pytest.mark.asyncio
class TestDelete:
    """Tests for forgetting rows once the state holds them, or the interview is over."""

    async def test_only_the_named_rows_of_the_session_are_deleted(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN two linked experiences of a session, and one of another session with the same id
        db = await get_db
        repository = LinkedSkillsRepository(db)
        await repository.save_linked(_linked("exp_0"))
        await repository.save_linked(_linked("exp_1"))
        await repository.save_linked(_linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the first one is deleted
        await repository.delete(SESSION_ID, ["exp_0"])

        # THEN expect only it to be gone
        assert [row.experience_id for row in await repository.find_linked(SESSION_ID)] == ["exp_1"]
        assert len(await repository.find_linked(OTHER_SESSION_ID)) == 1
        assert await db.get_collection(Collections.CONVERSATION_FLOW_LINKED_SKILLS).count_documents({}) == 2

    async def test_every_row_of_a_finished_session_is_deleted(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN two linked experiences of a session, and a row of another session
        repository = LinkedSkillsRepository(await get_db)
        await repository.save_linked(_linked("exp_0"))
        await repository.save_linked(_linked("exp_1"))
        await repository.save_linked(_linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the session's rows are deleted
        await repository.delete_session(SESSION_ID)

        # THEN expect none of them to be left
        assert await repository.find_linked(SESSION_ID) == []
        # AND expect the other session's row to be untouched
        assert len(await repository.find_linked(OTHER_SESSION_ID)) == 1


@pytest.mark.asyncio
class TestIndexes:
    """Tests for the indexes the app creates on the collection."""

    async def test_rows_nothing_merges_expire_on_their_own(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN the application database as the app sets it up
        db = await get_db

        # WHEN its indexes on the linked skills are read
        actual_indexes = await db.get_collection(Collections.CONVERSATION_FLOW_LINKED_SKILLS).index_information()

        # THEN expect the rows to expire from when they were linked
        actual_ttl = [index for index in actual_indexes.values() if index["key"] == [("linked_at", 1)]]
        assert len(actual_ttl) == 1
        assert actual_ttl[0]["expireAfterSeconds"] == LINKED_SKILLS_TTL.total_seconds()
