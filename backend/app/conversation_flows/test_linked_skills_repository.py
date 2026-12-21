# pylint: disable=missing-function-docstring,redefined-outer-name  # test names describe each test; pytest fixtures
"""Tests for :class:`LinkedSkillsRepository`, against an in-memory MongoDB with the indexes the app creates."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.conversation_flows._test_harness_doubles import a_skill
from app.conversation_flows.linked_skills_repository import LinkedSkills, LinkedSkillsRepository
from app.server_dependencies.database_collections import Collections
from app.server_dependencies.db_dependencies import CompassDBProvider

SESSION_ID = 1
OTHER_SESSION_ID = 2
CLAIM_TIMEOUT = timedelta(minutes=5)


@pytest.fixture(scope="function")
async def get_db(in_memory_application_database) -> AsyncIOMotorDatabase:
    db = await in_memory_application_database
    await CompassDBProvider.initialize_application_mongo_db(db, logging.getLogger(__name__))
    return db


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _linked(experience_id: str, session_id: int = SESSION_ID) -> LinkedSkills:
    return LinkedSkills(session_id=session_id, experience_id=experience_id,
                        experience_uuid=f"uuid of {experience_id} in session {session_id}",
                        status="done", started_at=_now(),
                        top_skills=[a_skill(f"top skill of {experience_id}")],
                        remaining_skills=[a_skill(f"other skill of {experience_id}")],
                        normalized_title=f"Normalized {experience_id}")


async def _claim(repository: LinkedSkillsRepository, experience_id: str, *, at: datetime,
                 session_id: int = SESSION_ID) -> bool:
    return await repository.claim(session_id, experience_id, started_at=at, stale_before=at - CLAIM_TIMEOUT)


async def _link(repository: LinkedSkillsRepository, linked: LinkedSkills) -> None:
    """Claim the experience and save its skills, as a link request does."""
    await _claim(repository, linked.experience_id, at=linked.started_at, session_id=linked.session_id)
    assert await repository.save_linked(linked) is True


@pytest.mark.asyncio
class TestClaim:
    """Tests for claiming an experience to link, the lock between link requests."""
    async def test_an_experience_nobody_is_linking_can_be_claimed(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an empty repository
        repository = LinkedSkillsRepository(await get_db)

        # WHEN an experience is claimed
        actual = await _claim(repository, "exp_0", at=_now())

        # THEN expect the claim to succeed
        assert actual is True

    async def test_an_experience_claimed_a_moment_ago_cannot_be_claimed(self,
                                                                        get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an experience another request claimed a moment ago
        repository = LinkedSkillsRepository(await get_db)
        given_now = _now()
        await _claim(repository, "exp_0", at=given_now)

        # WHEN it is claimed again
        actual = await _claim(repository, "exp_0", at=given_now + timedelta(seconds=1))

        # THEN expect the claim to be refused
        assert actual is False

    async def test_an_experience_claimed_too_long_ago_can_be_claimed_again(
            self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an experience a request claimed and never finished
        repository = LinkedSkillsRepository(await get_db)
        given_then = _now()
        await _claim(repository, "exp_0", at=given_then)

        # WHEN it is claimed after the claim has timed out
        actual = await _claim(repository, "exp_0", at=given_then + CLAIM_TIMEOUT * 2)

        # THEN expect the claim to succeed
        assert actual is True

    async def test_an_experience_already_linked_cannot_be_claimed(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an experience that is linked and waiting to be merged
        repository = LinkedSkillsRepository(await get_db)
        await _link(repository, _linked("exp_0"))

        # WHEN it is claimed, even long after
        actual = await _claim(repository, "exp_0", at=_now() + CLAIM_TIMEOUT * 2)

        # THEN expect the claim to be refused
        assert actual is False

    async def test_a_released_experience_can_be_claimed_again(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an experience whose linking failed and was released
        repository = LinkedSkillsRepository(await get_db)
        given_now = _now()
        await _claim(repository, "exp_0", at=given_now)
        await repository.release(SESSION_ID, "exp_0", started_at=given_now)

        # WHEN it is claimed again
        actual = await _claim(repository, "exp_0", at=given_now)

        # THEN expect the claim to succeed
        assert actual is True


@pytest.mark.asyncio
class TestFindLinked:
    """Tests for finding the skills waiting to be merged into the state."""
    async def test_only_the_linked_experiences_of_the_session_are_found(self,
                                                                       get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a linked experience, one still being linked, and one linked in another session
        repository = LinkedSkillsRepository(await get_db)
        given_linked = _linked("exp_0")
        await _link(repository, given_linked)
        await _claim(repository, "exp_1", at=_now())
        await _link(repository, _linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the linked experiences of the session are found
        actual = await repository.find_linked(SESSION_ID)

        # THEN expect only the linked one, with everything that was saved
        assert len(actual) == 1
        assert actual[0].experience_id == given_linked.experience_id
        assert actual[0].top_skills == given_linked.top_skills
        assert actual[0].remaining_skills == given_linked.remaining_skills
        assert actual[0].normalized_title == given_linked.normalized_title
        assert actual[0].experience_uuid == given_linked.experience_uuid


@pytest.mark.asyncio
class TestDelete:
    """Tests for forgetting rows once the state holds them, or the interview is over."""
    async def test_only_the_named_rows_of_the_session_are_deleted(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN two linked experiences of a session, and one of another session with the same id
        db = await get_db
        repository = LinkedSkillsRepository(db)
        await _link(repository, _linked("exp_0"))
        await _link(repository, _linked("exp_1"))
        await _link(repository, _linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the first one is deleted
        await repository.delete(SESSION_ID, ["exp_0"])

        # THEN expect only it to be gone
        assert [row.experience_id for row in await repository.find_linked(SESSION_ID)] == ["exp_1"]
        assert len(await repository.find_linked(OTHER_SESSION_ID)) == 1
        assert await db.get_collection(Collections.HARNESS_SESSION_LINKED_SKILLS).count_documents({}) == 2

    async def test_every_row_of_a_finished_session_is_deleted(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a linked experience and a claim of a session, and a row of another session
        repository = LinkedSkillsRepository(await get_db)
        await _link(repository, _linked("exp_0"))
        await _claim(repository, "exp_1", at=_now())
        await _link(repository, _linked("exp_0", session_id=OTHER_SESSION_ID))

        # WHEN the session's rows are deleted
        await repository.delete_session(SESSION_ID)

        # THEN expect none of them to be left, not even the claim
        assert await repository.find_linked(SESSION_ID) == []
        assert await _claim(repository, "exp_1", at=_now()) is True
        # AND expect the other session's row to be untouched
        assert len(await repository.find_linked(OTHER_SESSION_ID)) == 1


@pytest.mark.asyncio
class TestClaimOwnership:
    """Tests for a request only ever finishing or dropping the claim it made itself."""

    async def test_a_result_whose_claim_was_taken_over_is_dropped(self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a request that claimed an experience and ran past the timeout
        repository = LinkedSkillsRepository(await get_db)
        given_then = _now()
        await _claim(repository, "exp_0", at=given_then)
        # AND another request that took the claim over
        await _claim(repository, "exp_0", at=given_then + CLAIM_TIMEOUT * 2)

        # WHEN the first request saves what it found
        actual = await repository.save_linked(_linked("exp_0").model_copy(update={"started_at": given_then}))

        # THEN expect its result to be dropped, and the other request to keep its claim
        assert actual is False
        assert await repository.find_linked(SESSION_ID) == []
        assert await _claim(repository, "exp_0", at=given_then + CLAIM_TIMEOUT * 2) is False

    async def test_a_failed_request_does_not_release_a_claim_taken_over(self,
                                                                        get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a claim that another request took over
        repository = LinkedSkillsRepository(await get_db)
        given_then = _now()
        await _claim(repository, "exp_0", at=given_then)
        given_takeover = given_then + CLAIM_TIMEOUT * 2
        await _claim(repository, "exp_0", at=given_takeover)

        # WHEN the first request fails and releases its claim
        await repository.release(SESSION_ID, "exp_0", started_at=given_then)

        # THEN expect the other request's claim to still hold
        assert await _claim(repository, "exp_0", at=given_takeover + timedelta(seconds=1)) is False

    async def test_a_result_that_arrives_after_the_session_was_cleaned_up_is_dropped(
            self, get_db: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a request that claimed an experience
        db = await get_db
        repository = LinkedSkillsRepository(db)
        given_linked = _linked("exp_0")
        await _claim(repository, "exp_0", at=given_linked.started_at)
        # AND the interview ended, which deleted the session's rows
        await repository.delete_session(SESSION_ID)

        # WHEN the request saves what it found
        actual = await repository.save_linked(given_linked)

        # THEN expect it to be dropped rather than recreate a row nothing will ever merge
        assert actual is False
        assert await db.get_collection(Collections.HARNESS_SESSION_LINKED_SKILLS).count_documents({}) == 0
