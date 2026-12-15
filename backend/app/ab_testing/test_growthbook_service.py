from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from growthbook import AbstractAsyncStickyBucketService
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import ABTestConfig, ABTestsConfig, Targeting
from app.ab_testing.growthbook_service import SIGNED_UP_AT_ATTRIBUTE, GrowthBookABTestingService, \
    to_growthbook_condition
from app.ab_testing.sticky_bucket_service import STICKY_BUCKETS_COLLECTION, MongoStickyBucketService
from app.ab_testing.types import ABTestAttributes, Assignment, AssignmentUnit, Exposure, ExposureRecorder

GIVEN_KEY = "given_ab_test"
GIVEN_DEFAULT = "CONTROL"
GIVEN_FALLBACK = "FALLBACK"

ServiceFactory = Callable[..., Awaitable[GrowthBookABTestingService]]


def _config(**overrides: Any) -> ABTestsConfig:
    """One A/B test with the given fields (default: CONTROL and ARM_A, everyone going to ARM_A)."""
    ab_test: dict[str, Any] = {"default_arm": GIVEN_DEFAULT, "arms": {GIVEN_DEFAULT: 0.0, "ARM_A": 1.0}}
    return {GIVEN_KEY: ABTestConfig.model_validate(ab_test | overrides)}


def _attributes(user_id: str, session_id: int | None = 1, signed_up_at: datetime | None = None) -> ABTestAttributes:
    return ABTestAttributes(user_id=user_id, session_id=session_id, signed_up_at=signed_up_at)


def _recorder(exposures: list[Exposure]) -> ExposureRecorder:
    """:return: records the exposures into the given list."""

    async def _record(exposure: Exposure) -> None:
        exposures.append(exposure)

    return _record


@pytest_asyncio.fixture
async def application_db(in_memory_application_database: Awaitable[AsyncIOMotorDatabase]) -> AsyncIOMotorDatabase:
    return await in_memory_application_database


@pytest_asyncio.fixture
async def start_service(application_db: AsyncIOMotorDatabase) -> AsyncIterator[ServiceFactory]:
    """Starts services the way startup does (one per backend instance), and closes them after the test."""
    started: list[GrowthBookABTestingService] = []

    async def _start(config: ABTestsConfig,
                     sticky_bucket_service: AbstractAsyncStickyBucketService | None = None,
                     exposures: list[Exposure] | None = None) -> GrowthBookABTestingService:
        service = await GrowthBookABTestingService.create(
            config, sticky_bucket_service or MongoStickyBucketService(application_db),
            _recorder(exposures) if exposures is not None else None)
        started.append(service)
        return service

    yield _start
    for service in started:
        await service.close()


async def _assign(service: GrowthBookABTestingService, attributes: ABTestAttributes) -> Assignment:
    return await service.get_arm(GIVEN_KEY, attributes, fallback_arm=GIVEN_FALLBACK)


async def _assign_users(service: GrowthBookABTestingService, user_ids: list[str]) -> list[Assignment]:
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


class TestGrowthBookABTestingService:
    @pytest.mark.asyncio
    async def test_splits_users_by_the_configured_shares(self, start_service: ServiceFactory):
        # GIVEN an A/B test with three arms
        given_arms = {GIVEN_DEFAULT: 0.5, "ARM_A": 0.25, "ARM_B": 0.25}
        service = await start_service(_config(arms=given_arms))
        given_user_count = 2000

        # WHEN many users are assigned
        assignments = await _assign_users(service, [f"user-{i}" for i in range(given_user_count)])

        # THEN every user is in the A/B test
        assert all(assignment.in_ab_test and assignment.ab_test_key == GIVEN_KEY for assignment in assignments)
        # AND each arm gets about its share (hashing is random, so only close to the share, not exact)
        counts = Counter(assignment.arm for assignment in assignments)
        for arm, share in given_arms.items():
            assert counts[arm] / given_user_count == pytest.approx(share, abs=0.05)

    @pytest.mark.asyncio
    async def test_a_user_keeps_their_arm_when_the_shares_change(self, start_service: ServiceFactory):
        # GIVEN users assigned with an even split
        given_user_ids = [f"user-{i}" for i in range(20)]
        first_service = await start_service(_config(arms={GIVEN_DEFAULT: 0.5, "ARM_A": 0.5}))
        first = await _assign_users(first_service, given_user_ids)
        await first_service.close()  # waits for the assignments to be stored

        # WHEN the backend restarts with every new user going to ARM_A
        second_service = await start_service(_config(arms={GIVEN_DEFAULT: 0.0, "ARM_A": 1.0}))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone keeps the arm they had
        assert [a.arm for a in second] == [a.arm for a in first]
        assert all(assignment.sticky for assignment in second)
        # AND a new user gets the new split
        new_user = await _assign(second_service, _attributes("new-user"))
        assert new_user.arm == "ARM_A"

    @pytest.mark.asyncio
    async def test_a_new_bucket_version_assigns_everyone_again(self, start_service: ServiceFactory):
        # GIVEN users assigned while everyone got the default
        given_user_ids = [f"user-{i}" for i in range(5)]
        first_service = await start_service(_config(arms={GIVEN_DEFAULT: 1.0, "ARM_A": 0.0}))
        await _assign_users(first_service, given_user_ids)
        await first_service.close()

        # WHEN the bucket version is raised, with everyone going to ARM_A
        second_service = await start_service(_config(arms={GIVEN_DEFAULT: 0.0, "ARM_A": 1.0},
                                                     bucket_version=1))
        second = await _assign_users(second_service, given_user_ids)

        # THEN everyone is assigned again
        assert all(assignment.arm == "ARM_A" and not assignment.sticky for assignment in second)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_unit, expected_stored_id", [
        (AssignmentUnit.USER, "user_id||user-1"),
        (AssignmentUnit.SESSION, "session_id||42"),
    ])
    async def test_stores_the_arm_per_unit(self, start_service: ServiceFactory,
                                               application_db: AsyncIOMotorDatabase,
                                               given_unit: AssignmentUnit, expected_stored_id: str):
        # GIVEN an A/B test that assigns per user or per session
        service = await start_service(_config(unit=given_unit))

        # WHEN a user is assigned in a session
        assignment = await _assign(service, _attributes("user-1", session_id=42))
        await service.close()

        # THEN the arm is stored for that unit only
        stored = await application_db.get_collection(STICKY_BUCKETS_COLLECTION).find({}).to_list(None)
        assert [document["_id"] for document in stored] == [expected_stored_id]
        assert list(stored[0]["assignments"].values()) == [assignment.arm]

    @pytest.mark.asyncio
    async def test_session_unit_assigns_each_session_separately(self, start_service: ServiceFactory):
        # GIVEN a per-session A/B test with an even split
        service = await start_service(_config(unit=AssignmentUnit.SESSION,
                                              arms={GIVEN_DEFAULT: 0.5, "ARM_A": 0.5}))

        # WHEN the same user is assigned in many sessions
        assignments = [await _assign(service, _attributes("user-1", session_id=i)) for i in range(50)]

        # THEN they get both arms across their sessions
        assert {assignment.arm for assignment in assignments} == {GIVEN_DEFAULT, "ARM_A"}

    @pytest.mark.asyncio
    async def test_session_unit_without_a_session_gives_the_default(self, start_service: ServiceFactory,
                                                                    application_db: AsyncIOMotorDatabase):
        # GIVEN a per-session A/B test, everyone going to ARM_A
        service = await start_service(_config(unit=AssignmentUnit.SESSION))

        # WHEN a user is assigned without a session
        actual = await _assign(service, _attributes("user-1", session_id=None))
        await service.close()

        # THEN they get the default, outside the A/B test
        assert actual == Assignment.not_in_ab_test(GIVEN_KEY, GIVEN_DEFAULT)
        # AND nothing is stored
        assert await application_db.get_collection(STICKY_BUCKETS_COLLECTION).count_documents({}) == 0

    @pytest.mark.asyncio
    async def test_get_assignments_assigns_every_configured_ab_test(self, start_service: ServiceFactory):
        # GIVEN two A/B tests, one everyone takes part in and one that is off
        given_ab_test: dict[str, Any] = {"default_arm": GIVEN_DEFAULT,
                                         "arms": {GIVEN_DEFAULT: 0.0, "ARM_A": 1.0}}
        service = await start_service({
            "running": ABTestConfig.model_validate(given_ab_test),
            "off": ABTestConfig.model_validate(given_ab_test | {"enabled": False})})

        # WHEN a user's assignments are requested
        actual = await service.get_assignments(_attributes("user-1"))

        # THEN they get the same arm as from get_arm, for each A/B test
        assert actual == {
            "running": Assignment(ab_test_key="running", arm="ARM_A", in_ab_test=True, sticky=False),
            "off": Assignment.not_in_ab_test("off", GIVEN_DEFAULT)}

    @pytest.mark.asyncio
    async def test_targeting_only_lets_in_users_who_signed_up_after_the_start(self, start_service: ServiceFactory,
                                                                             application_db: AsyncIOMotorDatabase):
        # GIVEN an A/B test for users who signed up from its start on, all of them going to ARM_A
        given_start = datetime(2027, 1, 15, tzinfo=timezone.utc)
        service = await start_service(_config(targeting=Targeting(signed_up_after=given_start)))

        # WHEN a new user, an existing user and a user with an unknown signup time are assigned
        new_user = await _assign(service, _attributes("new", signed_up_at=given_start + timedelta(hours=1)))
        # (Mongo returns naive UTC datetimes)
        existing_user = await _assign(
            service, _attributes("existing", signed_up_at=(given_start - timedelta(days=1)).replace(tzinfo=None)))
        unknown_user = await _assign(service, _attributes("unknown"))
        await service.close()

        # THEN only the new user is in the A/B test
        assert new_user.in_ab_test and new_user.arm == "ARM_A"
        # AND the others get the default, outside it
        for actual in (existing_user, unknown_user):
            assert not actual.in_ab_test and actual.arm == GIVEN_DEFAULT
        # AND nothing is stored for them
        stored = await application_db.get_collection(STICKY_BUCKETS_COLLECTION).find({}).to_list(None)
        assert [document["_id"] for document in stored] == ["user_id||new"]

    @pytest.mark.asyncio
    async def test_targeting_compares_fractions_of_a_second(self, start_service: ServiceFactory):
        # GIVEN an A/B test that starts 0.9 seconds into a second
        given_start = datetime(2027, 1, 15, 0, 0, 0, 900000, tzinfo=timezone.utc)
        service = await start_service(_config(targeting=Targeting(signed_up_after=given_start)))

        # WHEN users who signed up within that second, before and at the start, are assigned
        before = await _assign(service, _attributes("before", signed_up_at=given_start - timedelta(milliseconds=800)))
        at_start = await _assign(service, _attributes("at-start", signed_up_at=given_start))

        # THEN only the one at the start is in the A/B test
        assert not before.in_ab_test
        assert at_start.in_ab_test

    @pytest.mark.asyncio
    async def test_assigned_users_keep_their_arm_when_targeting_is_added(self, start_service: ServiceFactory):
        # GIVEN a user assigned to ARM_A while there was no targeting
        given_signup = datetime(2027, 1, 1, tzinfo=timezone.utc)
        given_user = _attributes("existing", signed_up_at=given_signup)
        first_service = await start_service(_config())
        first = await _assign(first_service, given_user)
        await first_service.close()

        # WHEN targeting is added that excludes them
        second_service = await start_service(
            _config(targeting=Targeting(signed_up_after=given_signup + timedelta(days=1))))
        second = await _assign(second_service, given_user)

        # THEN they keep their arm
        assert second.arm == first.arm
        assert second.sticky

    @pytest.mark.asyncio
    async def test_a_disabled_ab_test_gives_the_default(self, start_service: ServiceFactory,
                                                           application_db: AsyncIOMotorDatabase):
        # GIVEN a disabled A/B test
        service = await start_service(_config(enabled=False))

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))
        await service.close()

        # THEN they get the default, outside the A/B test
        assert actual == Assignment(ab_test_key=GIVEN_KEY, arm=GIVEN_DEFAULT, in_ab_test=False,
                                    sticky=False)
        # AND nothing is stored
        assert await application_db.get_collection(STICKY_BUCKETS_COLLECTION).count_documents({}) == 0

    @pytest.mark.asyncio
    async def test_an_unknown_ab_test_gives_the_fallback(self, start_service: ServiceFactory):
        # GIVEN no A/B test with the requested key is configured
        service = await start_service({})

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))

        # THEN they get the fallback, outside the A/B test
        assert actual == Assignment(ab_test_key=GIVEN_KEY, arm=GIVEN_FALLBACK, in_ab_test=False,
                                    sticky=False)

    @pytest.mark.asyncio
    async def test_gives_the_default_when_the_assignments_cannot_be_read(self, start_service: ServiceFactory):
        # GIVEN the stored assignments cannot be read
        given_sticky_bucket_service = AsyncMock(spec=AbstractAsyncStickyBucketService)
        given_sticky_bucket_service.get_all_assignments.side_effect = Exception("db down")
        service = await start_service(_config(), given_sticky_bucket_service)

        # WHEN a user is assigned
        actual = await _assign(service, _attributes("user-1"))

        # THEN they get the default, outside the A/B test, and the request does not fail
        assert actual == Assignment(ab_test_key=GIVEN_KEY, arm=GIVEN_DEFAULT, in_ab_test=False,
                                    sticky=False)


class TestExposures:
    @pytest.mark.asyncio
    async def test_reports_a_user_taking_part_once(self, start_service: ServiceFactory):
        # GIVEN an A/B test every user takes part in, everyone going to ARM_A
        exposures: list[Exposure] = []
        service = await start_service(_config(bucket_version=3), exposures=exposures)

        # WHEN a user is assigned twice
        await _assign(service, _attributes("user-1", session_id=42))
        await _assign(service, _attributes("user-1", session_id=42))
        await service.close()  # waits for the exposures to be reported

        # THEN their exposure is reported once, for the user only
        assert exposures == [Exposure(ab_test_key=GIVEN_KEY, arm="ARM_A", bucket_version=3, unit=AssignmentUnit.USER,
                                      user_id="user-1", session_id=None)]

    @pytest.mark.asyncio
    async def test_reports_the_session_of_a_session_based_ab_test(self, start_service: ServiceFactory):
        # GIVEN a session-based A/B test
        exposures: list[Exposure] = []
        service = await start_service(_config(unit=AssignmentUnit.SESSION), exposures=exposures)

        # WHEN a user is assigned in two sessions
        await _assign(service, _attributes("user-1", session_id=1))
        await _assign(service, _attributes("user-1", session_id=2))
        await service.close()

        # THEN an exposure is reported for each session
        assert [(exposure.user_id, exposure.session_id) for exposure in exposures] == [("user-1", 1), ("user-1", 2)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_config, given_attributes", [
        pytest.param({"targeting": Targeting(signed_up_after=datetime(2027, 1, 15, tzinfo=timezone.utc))},
                     _attributes("existing", signed_up_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
                     id="not targeted"),
        pytest.param({"enabled": False}, _attributes("user-1"), id="disabled"),
        pytest.param({"unit": AssignmentUnit.SESSION}, _attributes("user-1", session_id=None),
                     id="session-based, without a session"),
    ])
    async def test_reports_no_exposure_for_a_user_outside_the_ab_test(self, start_service: ServiceFactory,
                                                                       given_config: dict[str, Any],
                                                                       given_attributes: ABTestAttributes):
        # GIVEN an A/B test the user does not take part in
        exposures: list[Exposure] = []
        service = await start_service(_config(**given_config), exposures=exposures)

        # WHEN they are assigned
        actual = await _assign(service, given_attributes)
        await service.close()

        # THEN they get the default arm, and no exposure is reported
        assert not actual.in_ab_test
        assert not exposures
