from collections.abc import Awaitable
from typing import Any
from unittest.mock import AsyncMock

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from features.experiments.sticky_bucket_service import STICKY_BUCKETS_COLLECTION, MongoStickyBucketService

GIVEN_ATTRIBUTE_NAME = "user_id"
GIVEN_ATTRIBUTE_VALUE = "user-1"
NO_WAIT = (0.0, 0.0)


def _doc(assignments: dict[str, str]) -> dict[str, Any]:
    """An assignment doc in the shape GrowthBook saves."""
    return {"attributeName": GIVEN_ATTRIBUTE_NAME, "attributeValue": GIVEN_ATTRIBUTE_VALUE, "assignments": assignments}


class TestMongoStickyBucketService:
    @pytest.mark.asyncio
    async def test_saves_from_two_instances_keep_both_assignments(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN two backend instances that each assigned the same user in a different experiment, without seeing the
        # other's assignment
        db = await in_memory_application_database
        first, second = MongoStickyBucketService(db), MongoStickyBucketService(db)
        given_first = {"experiment_a__0": "CONTROL"}
        given_second = {"experiment_b__0": "VARIANT_A"}

        # WHEN both save
        await first.save_assignments(_doc(given_first))
        await second.save_assignments(_doc(given_second))

        # THEN both assignments are stored
        actual = await first.get_assignments(GIVEN_ATTRIBUTE_NAME, GIVEN_ATTRIBUTE_VALUE)
        assert actual == _doc(given_first | given_second)

    @pytest.mark.asyncio
    async def test_retries_a_failed_save(self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN storing fails once, then works
        service = MongoStickyBucketService(await in_memory_application_database, retry_delays_in_seconds=NO_WAIT)
        real_update_one = service._collection.update_one  # pylint: disable=protected-access
        attempts: list[str] = []

        async def _fail_once(*args: Any, **kwargs: Any) -> Any:
            attempts.append("attempt")
            if len(attempts) == 1:
                raise Exception("db down")  # pylint: disable=broad-exception-raised
            return await real_update_one(*args, **kwargs)

        service._collection.update_one = AsyncMock(  # type: ignore[method-assign] # pylint: disable=protected-access
            side_effect=_fail_once)
        given_assignments = {"experiment_a__0": "VARIANT_A"}

        # WHEN an assignment is saved
        await service.save_assignments(_doc(given_assignments))

        # THEN it is stored on the second attempt
        assert len(attempts) == 2
        assert await service.get_assignments(GIVEN_ATTRIBUTE_NAME, GIVEN_ATTRIBUTE_VALUE) == _doc(given_assignments)

    @pytest.mark.asyncio
    async def test_gives_up_after_the_last_attempt(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN storing always fails
        db = await in_memory_application_database
        service = MongoStickyBucketService(db, retry_delays_in_seconds=NO_WAIT)
        given_error = Exception("db down")
        service._collection.update_one = AsyncMock(  # type: ignore[method-assign] # pylint: disable=protected-access
            side_effect=given_error)

        # WHEN an assignment is saved
        # THEN the error is raised after one attempt per retry delay, plus the first one
        with pytest.raises(Exception) as raised:
            await service.save_assignments(_doc({"experiment_a__0": "VARIANT_A"}))
        assert raised.value is given_error
        assert service._collection.update_one.await_count == len(NO_WAIT) + 1  # pylint: disable=protected-access
        # AND nothing is stored
        assert await db.get_collection(STICKY_BUCKETS_COLLECTION).count_documents({}) == 0
