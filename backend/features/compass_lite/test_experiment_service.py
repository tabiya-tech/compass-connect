from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio
from motor.motor_asyncio import AsyncIOMotorDatabase

from features.compass_lite.config import CompassExperimentConfig
from features.compass_lite.experiment_service import CompassExperimentService
from features.compass_lite.sticky_bucket_service import STICKY_BUCKETS_COLLECTION, MongoStickyBucketService
from features.compass_lite.types import CLASSIC_VARIANT, AssignmentUnit, CompassExperienceAssignment

ServiceFactory = Callable[[CompassExperimentConfig], Awaitable[CompassExperimentService]]


@pytest_asyncio.fixture
async def application_db(in_memory_application_database: Awaitable[AsyncIOMotorDatabase]) -> AsyncIOMotorDatabase:
    return await in_memory_application_database


@pytest_asyncio.fixture
async def start_service(application_db: AsyncIOMotorDatabase) -> AsyncIterator[ServiceFactory]:
    """Starts services the way the feature does (a new one per backend instance), and closes them after the test."""
    started: list[CompassExperimentService] = []

    async def _start(config: CompassExperimentConfig) -> CompassExperimentService:
        service = CompassExperimentService(config, MongoStickyBucketService(application_db))
        await service.start()
        started.append(service)
        return service

    yield _start
    for service in started:
        await service.close()


async def _assign_users(service: CompassExperimentService, user_ids: list[str]) -> list[CompassExperienceAssignment]:
    return [await service.assign(user_id=user_id, session_id=1) for user_id in user_ids]


class TestCompassExperimentService:
    @pytest.mark.asyncio
    async def test_splits_users_by_the_configured_shares(self, start_service: ServiceFactory):
        # GIVEN an experiment with three buckets
        given_config = CompassExperimentConfig(variants={CLASSIC_VARIANT: 0.5, "grid_s3_b_d3": 0.25,
                                                         "grid_s3_b_d6": 0.25})
        service = await start_service(given_config)
        given_user_count = 2000

        # WHEN many users are assigned
        assignments = await _assign_users(service, [f"user-{i}" for i in range(given_user_count)])

        # THEN every user is in the experiment
        assert all(assignment.in_experiment for assignment in assignments)
        # AND each bucket gets about its share (hashing is random, so only close to the share, not exact)
        counts = Counter(assignment.variant for assignment in assignments)
        for variant, share in given_config.variants.items():
            assert counts[variant] / given_user_count == pytest.approx(share, abs=0.05)

    @pytest.mark.asyncio
    async def test_a_user_keeps_their_bucket_when_the_shares_change(self, start_service: ServiceFactory):
        # GIVEN users assigned with an even split
        given_user_ids = [f"user-{i}" for i in range(20)]
        first_service = await start_service(CompassExperimentConfig(variants={CLASSIC_VARIANT: 0.5, "lite": 0.5}))
        first = await _assign_users(first_service, given_user_ids)
        await first_service.close()  # waits for the sticky buckets to be stored

        # WHEN the backend restarts with every new user going to lite
        second_service = await start_service(CompassExperimentConfig(variants={CLASSIC_VARIANT: 0.0, "lite": 1.0}))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone keeps the bucket they had
        assert [a.variant for a in second] == [a.variant for a in first]
        assert all(assignment.sticky for assignment in second)
        # AND a new user gets the new split
        new_user = await second_service.assign(user_id="new-user", session_id=1)
        assert new_user.variant == "lite"

    @pytest.mark.asyncio
    async def test_a_new_bucket_version_assigns_everyone_again(self, start_service: ServiceFactory):
        # GIVEN users assigned while everyone got classic
        given_user_ids = [f"user-{i}" for i in range(5)]
        first_service = await start_service(CompassExperimentConfig(variants={CLASSIC_VARIANT: 1.0, "lite": 0.0}))
        await _assign_users(first_service, given_user_ids)
        await first_service.close()

        # WHEN the bucket version is raised, with everyone going to lite
        second_service = await start_service(CompassExperimentConfig(variants={CLASSIC_VARIANT: 0.0, "lite": 1.0},
                                                                     bucket_version=1))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone is assigned again
        assert all(assignment.variant == "lite" and not assignment.sticky for assignment in second)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_unit, expected_stored_id", [
        (AssignmentUnit.USER, "user_id||user-1"),
        (AssignmentUnit.SESSION, "session_id||42"),
    ])
    async def test_stores_the_bucket_per_unit(self, start_service: ServiceFactory, application_db: AsyncIOMotorDatabase,
                                              given_unit: AssignmentUnit, expected_stored_id: str):
        # GIVEN an experiment that assigns per user or per session
        service = await start_service(CompassExperimentConfig(unit=given_unit,
                                                              variants={CLASSIC_VARIANT: 0.5, "lite": 0.5}))

        # WHEN a user is assigned in a session
        assignment = await service.assign(user_id="user-1", session_id=42)
        await service.close()

        # THEN the bucket is stored for that unit only
        stored = await application_db.get_collection(STICKY_BUCKETS_COLLECTION).find({}).to_list(None)
        assert [document["_id"] for document in stored] == [expected_stored_id]
        assert list(stored[0]["assignments"].values()) == [assignment.variant]

    @pytest.mark.asyncio
    async def test_users_outside_the_coverage_get_classic(self, start_service: ServiceFactory):
        # GIVEN an experiment that covers no one
        service = await start_service(CompassExperimentConfig(variants={CLASSIC_VARIANT: 0.0, "lite": 1.0},
                                                              coverage=0.0))

        # WHEN a user is assigned
        actual = await service.assign(user_id="user-1", session_id=1)

        # THEN they get classic, outside the experiment
        assert actual.variant == CLASSIC_VARIANT
        assert not actual.in_experiment
