from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from growthbook import AbstractAsyncStickyBucketService
from motor.motor_asyncio import AsyncIOMotorDatabase

from features.experiments.config import ExperimentConfig, ExperimentsConfig, Targeting
from features.experiments.growthbook_service import SIGNED_UP_AT_ATTRIBUTE, GrowthBookExperimentService, \
    to_growthbook_condition
from features.experiments.sticky_bucket_service import STICKY_BUCKETS_COLLECTION, MongoStickyBucketService
from features.experiments.types import Assignment, AssignmentUnit, ExperimentAttributes

GIVEN_KEY = "given_experiment"
GIVEN_DEFAULT = "CONTROL"
GIVEN_FALLBACK = "FALLBACK"

ServiceFactory = Callable[..., Awaitable[GrowthBookExperimentService]]


def _config(**overrides: Any) -> ExperimentsConfig:
    """One experiment with the given fields (default: CONTROL and VARIANT_A, everyone going to VARIANT_A)."""
    experiment: dict[str, Any] = {"default_variant": GIVEN_DEFAULT, "variants": {GIVEN_DEFAULT: 0.0, "VARIANT_A": 1.0}}
    return ExperimentsConfig(experiments={GIVEN_KEY: ExperimentConfig.model_validate(experiment | overrides)})


def _attributes(user_id: str, session_id: int | None = 1, signed_up_at: datetime | None = None) -> ExperimentAttributes:
    return ExperimentAttributes(user_id=user_id, session_id=session_id, signed_up_at=signed_up_at)


@pytest_asyncio.fixture
async def application_db(in_memory_application_database: Awaitable[AsyncIOMotorDatabase]) -> AsyncIOMotorDatabase:
    return await in_memory_application_database


@pytest_asyncio.fixture
async def start_service(application_db: AsyncIOMotorDatabase) -> AsyncIterator[ServiceFactory]:
    """Starts services the way the feature does (one per backend instance), and closes them after the test."""
    started: list[GrowthBookExperimentService] = []

    async def _start(config: ExperimentsConfig,
                     sticky_bucket_service: AbstractAsyncStickyBucketService | None = None) \
            -> GrowthBookExperimentService:
        service = await GrowthBookExperimentService.create(
            config, sticky_bucket_service or MongoStickyBucketService(application_db))
        started.append(service)
        return service

    yield _start
    for service in started:
        await service.close()


async def _assign(service: GrowthBookExperimentService, attributes: ExperimentAttributes) -> Assignment:
    return await service.get_variant(GIVEN_KEY, attributes, fallback_variant=GIVEN_FALLBACK)


async def _assign_users(service: GrowthBookExperimentService, user_ids: list[str]) -> list[Assignment]:
    return [await _assign(service, _attributes(user_id)) for user_id in user_ids]


class TestToGrowthBookCondition:
    def test_targets_users_who_signed_up_at_or_after_the_start_in_unix_seconds(self):
        # GIVEN targeting from a start time
        given_start = datetime(2027, 1, 15, tzinfo=timezone.utc)

        # WHEN it becomes a GrowthBook condition
        actual = to_growthbook_condition(Targeting(signed_up_after=given_start))

        # THEN it matches signup times at or after the start, in unix seconds (GrowthBook compares strings as text)
        assert actual == {SIGNED_UP_AT_ATTRIBUTE: {"$gte": given_start.timestamp()}}

    def test_no_targeting_gives_no_condition(self):
        # GIVEN no targeting
        # WHEN it becomes a GrowthBook condition
        # THEN there is none
        assert to_growthbook_condition(Targeting()) is None


class TestGrowthBookExperimentService:
    @pytest.mark.asyncio
    async def test_splits_users_by_the_configured_shares(self, start_service: ServiceFactory):
        # GIVEN an experiment with three variants
        given_variants = {GIVEN_DEFAULT: 0.5, "VARIANT_A": 0.25, "VARIANT_B": 0.25}
        service = await start_service(_config(variants=given_variants))
        given_user_count = 2000

        # WHEN many users are assigned
        assignments = await _assign_users(service, [f"user-{i}" for i in range(given_user_count)])

        # THEN every user is in the experiment
        assert all(assignment.in_experiment and assignment.experiment_key == GIVEN_KEY for assignment in assignments)
        # AND each variant gets about its share (hashing is random, so only close to the share, not exact)
        counts = Counter(assignment.variant for assignment in assignments)
        for variant, share in given_variants.items():
            assert counts[variant] / given_user_count == pytest.approx(share, abs=0.05)

    @pytest.mark.asyncio
    async def test_a_user_keeps_their_variant_when_the_shares_change(self, start_service: ServiceFactory):
        # GIVEN users assigned with an even split
        given_user_ids = [f"user-{i}" for i in range(20)]
        first_service = await start_service(_config(variants={GIVEN_DEFAULT: 0.5, "VARIANT_A": 0.5}))
        first = await _assign_users(first_service, given_user_ids)
        await first_service.close()  # waits for the assignments to be stored

        # WHEN the backend restarts with every new user going to VARIANT_A
        second_service = await start_service(_config(variants={GIVEN_DEFAULT: 0.0, "VARIANT_A": 1.0}))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone keeps the variant they had
        assert [a.variant for a in second] == [a.variant for a in first]
        assert all(assignment.sticky for assignment in second)
        # AND a new user gets the new split
        new_user = await _assign(second_service, _attributes("new-user"))
        assert new_user.variant == "VARIANT_A"

    @pytest.mark.asyncio
    async def test_a_new_bucket_version_assigns_everyone_again(self, start_service: ServiceFactory):
        # GIVEN users assigned while everyone got the default
        given_user_ids = [f"user-{i}" for i in range(5)]
        first_service = await start_service(_config(variants={GIVEN_DEFAULT: 1.0, "VARIANT_A": 0.0}))
        await _assign_users(first_service, given_user_ids)
        await first_service.close()

        # WHEN the bucket version is raised, with everyone going to VARIANT_A
        second_service = await start_service(_config(variants={GIVEN_DEFAULT: 0.0, "VARIANT_A": 1.0},
                                                     bucket_version=1))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone is assigned again
        assert all(assignment.variant == "VARIANT_A" and not assignment.sticky for assignment in second)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_unit, expected_stored_id", [
        (AssignmentUnit.USER, "user_id||user-1"),
        (AssignmentUnit.SESSION, "session_id||42"),
    ])
    async def test_stores_the_variant_per_unit(self, start_service: ServiceFactory,
                                               application_db: AsyncIOMotorDatabase,
                                               given_unit: AssignmentUnit, expected_stored_id: str):
        # GIVEN an experiment that assigns per user or per session
        service = await start_service(_config(unit=given_unit))

        # WHEN a user is assigned in a session
        assignment = await _assign(service, _attributes("user-1", session_id=42))
        await service.close()

        # THEN the variant is stored for that unit only
        stored = await application_db.get_collection(STICKY_BUCKETS_COLLECTION).find({}).to_list(None)
        assert [document["_id"] for document in stored] == [expected_stored_id]
        assert list(stored[0]["assignments"].values()) == [assignment.variant]

    @pytest.mark.asyncio
    async def test_session_unit_assigns_each_session_separately(self, start_service: ServiceFactory):
        # GIVEN a per-session experiment with an even split
        service = await start_service(_config(unit=AssignmentUnit.SESSION,
                                              variants={GIVEN_DEFAULT: 0.5, "VARIANT_A": 0.5}))

        # WHEN the same user is assigned in many sessions
        assignments = [await _assign(service, _attributes("user-1", session_id=i)) for i in range(50)]

        # THEN they get both variants across their sessions
        assert {assignment.variant for assignment in assignments} == {GIVEN_DEFAULT, "VARIANT_A"}

    @pytest.mark.asyncio
    async def test_session_unit_without_a_session_gives_the_default(self, start_service: ServiceFactory,
                                                                    application_db: AsyncIOMotorDatabase):
        # GIVEN a per-session experiment, everyone going to VARIANT_A
        service = await start_service(_config(unit=AssignmentUnit.SESSION))

        # WHEN a user is assigned without a session
        actual = await _assign(service, _attributes("user-1", session_id=None))
        await service.close()

        # THEN they get the default, outside the experiment
        assert actual == Assignment.not_in_experiment(GIVEN_KEY, GIVEN_DEFAULT)
        # AND nothing is stored
        assert await application_db.get_collection(STICKY_BUCKETS_COLLECTION).count_documents({}) == 0

    @pytest.mark.asyncio
    async def test_get_assignments_assigns_every_configured_experiment(self, start_service: ServiceFactory):
        # GIVEN two experiments, one everyone takes part in and one that is off
        given_experiment: dict[str, Any] = {"default_variant": GIVEN_DEFAULT,
                                            "variants": {GIVEN_DEFAULT: 0.0, "VARIANT_A": 1.0}}
        service = await start_service(ExperimentsConfig(experiments={
            "running": ExperimentConfig.model_validate(given_experiment),
            "off": ExperimentConfig.model_validate(given_experiment | {"enabled": False})}))

        # WHEN a user's assignments are requested
        actual = await service.get_assignments(_attributes("user-1"))

        # THEN they get the same variant as from get_variant, for each experiment
        assert actual == {
            "running": Assignment(experiment_key="running", variant="VARIANT_A", in_experiment=True, sticky=False),
            "off": Assignment.not_in_experiment("off", GIVEN_DEFAULT)}

    @pytest.mark.asyncio
    async def test_targeting_only_lets_in_users_who_signed_up_after_the_start(self, start_service: ServiceFactory,
                                                                             application_db: AsyncIOMotorDatabase):
        # GIVEN an experiment for users who signed up from its start on, all of them going to VARIANT_A
        given_start = datetime(2027, 1, 15, tzinfo=timezone.utc)
        service = await start_service(_config(targeting=Targeting(signed_up_after=given_start)))

        # WHEN a new user, an existing user and a user with an unknown signup time are assigned
        new_user = await _assign(service, _attributes("new", signed_up_at=given_start + timedelta(hours=1)))
        # (Mongo returns naive UTC datetimes)
        existing_user = await _assign(
            service, _attributes("existing", signed_up_at=(given_start - timedelta(days=1)).replace(tzinfo=None)))
        unknown_user = await _assign(service, _attributes("unknown"))
        await service.close()

        # THEN only the new user is in the experiment
        assert new_user.in_experiment and new_user.variant == "VARIANT_A"
        # AND the others get the default, outside it
        for actual in (existing_user, unknown_user):
            assert not actual.in_experiment and actual.variant == GIVEN_DEFAULT
        # AND nothing is stored for them
        stored = await application_db.get_collection(STICKY_BUCKETS_COLLECTION).find({}).to_list(None)
        assert [document["_id"] for document in stored] == ["user_id||new"]

    @pytest.mark.asyncio
    async def test_targeting_compares_fractions_of_a_second(self, start_service: ServiceFactory):
        # GIVEN an experiment that starts 0.9 seconds into a second
        given_start = datetime(2027, 1, 15, 0, 0, 0, 900000, tzinfo=timezone.utc)
        service = await start_service(_config(targeting=Targeting(signed_up_after=given_start)))

        # WHEN users who signed up within that second, before and at the start, are assigned
        before = await _assign(service, _attributes("before", signed_up_at=given_start - timedelta(milliseconds=800)))
        at_start = await _assign(service, _attributes("at-start", signed_up_at=given_start))

        # THEN only the one at the start is in the experiment
        assert not before.in_experiment
        assert at_start.in_experiment

    @pytest.mark.asyncio
    async def test_assigned_users_keep_their_variant_when_targeting_is_added(self, start_service: ServiceFactory):
        # GIVEN a user assigned to VARIANT_A while there was no targeting
        given_signup = datetime(2027, 1, 1, tzinfo=timezone.utc)
        given_user = _attributes("existing", signed_up_at=given_signup)
        first_service = await start_service(_config())
        first = await _assign(first_service, given_user)
        await first_service.close()

        # WHEN targeting is added that excludes them
        second_service = await start_service(
            _config(targeting=Targeting(signed_up_after=given_signup + timedelta(days=1))))
        second = await _assign(second_service, given_user)

        # THEN they keep their variant
        assert second.variant == first.variant
        assert second.sticky

    @pytest.mark.asyncio
    async def test_a_disabled_experiment_gives_the_default(self, start_service: ServiceFactory,
                                                           application_db: AsyncIOMotorDatabase):
        # GIVEN a disabled experiment
        service = await start_service(_config(enabled=False))

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))
        await service.close()

        # THEN they get the default, outside the experiment
        assert actual == Assignment(experiment_key=GIVEN_KEY, variant=GIVEN_DEFAULT, in_experiment=False,
                                    sticky=False)
        # AND nothing is stored
        assert await application_db.get_collection(STICKY_BUCKETS_COLLECTION).count_documents({}) == 0

    @pytest.mark.asyncio
    async def test_an_unknown_experiment_gives_the_fallback(self, start_service: ServiceFactory):
        # GIVEN no experiment with the requested key is configured
        service = await start_service(ExperimentsConfig())

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))

        # THEN they get the fallback, outside the experiment
        assert actual == Assignment(experiment_key=GIVEN_KEY, variant=GIVEN_FALLBACK, in_experiment=False,
                                    sticky=False)

    @pytest.mark.asyncio
    async def test_gives_the_default_when_the_assignments_cannot_be_read(self, start_service: ServiceFactory):
        # GIVEN the stored assignments cannot be read
        given_sticky_bucket_service = AsyncMock(spec=AbstractAsyncStickyBucketService)
        given_sticky_bucket_service.get_all_assignments.side_effect = Exception("db down")
        service = await start_service(_config(), given_sticky_bucket_service)

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))

        # THEN they get the default, outside the experiment, and the request does not fail
        assert actual == Assignment(experiment_key=GIVEN_KEY, variant=GIVEN_DEFAULT, in_experiment=False,
                                    sticky=False)

