"""
Tests for the module analytics without conversation sessions (Job Readiness, Jobs, Career Explorer), filtered by an arm
of a user-based A/B test: only the users exposed to the arm count, and only what they did from their first exposure on.

Every test reads the same scenario, on one day, in an A/B test with the arms CONTROL and FRIENDLY:
  - user-a (Test School): exposed to CONTROL at 09:00
  - user-b (Test School): exposed to FRIENDLY at 09:00
  - user-c (Other School): exposed to CONTROL at 12:00, after doing some things at 10:00 or 11:00
  - user-d: never exposed
"""
from datetime import datetime, timezone
from typing import Any, Awaitable

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.analytics.ab_tests.repository import SessionBasedABTestNotSupportedError
from app.analytics.ab_tests.test_utils import exposure_event
from app.analytics.ab_tests.types import ABTestArmFilter
from app.analytics.modules.repository import (
    CareerExplorerModuleRepository,
    JobReadinessAnalyticsRepository,
    JobsModuleAnalyticsRepository,
)
from app.metrics.common import hash_metric_value
from app.metrics.constants import EventType
from app.server_dependencies.database_collections import Collections
from common_libs.time_utilities import datetime_to_mongo_date

_AB_TEST_KEY = "welcome_message"
_DAY = datetime(2026, 1, 10, tzinfo=timezone.utc)
_DAY_END = datetime(2026, 1, 10, 23, 59, 59, 999999, tzinfo=timezone.utc)

_CONTROL = ABTestArmFilter(ab_test_key=_AB_TEST_KEY, arm="CONTROL")
_FRIENDLY = ABTestArmFilter(ab_test_key=_AB_TEST_KEY, arm="FRIENDLY")
_NO_ONE_EXPOSED = ABTestArmFilter(ab_test_key=_AB_TEST_KEY, arm="NOBODY")


def _at(hour: int) -> datetime:
    return _DAY.replace(hour=hour)


def _metric_event(event_type: EventType, user_id: str, at: datetime, **fields: Any) -> dict:
    return {"event_type": event_type.value, "anonymized_user_id": hash_metric_value(user_id),
            "timestamp": datetime_to_mongo_date(at), **fields}


def _conversation(user_id: str, at: datetime, *, as_string: bool = False, **fields: Any) -> dict:
    """A conversation document, with created_at as the conversation types store it (an ISO string), or a date."""
    return {"user_id": user_id, "created_at": at.isoformat() if as_string else datetime_to_mongo_date(at), **fields}


@pytest.fixture(scope="function")
async def scenario_dbs(
    in_memory_application_database: Awaitable[AsyncIOMotorDatabase],
    in_memory_userdata_database: Awaitable[AsyncIOMotorDatabase],
    in_memory_metrics_database: Awaitable[AsyncIOMotorDatabase],
    in_memory_career_explorer_database: Awaitable[AsyncIOMotorDatabase],
) -> tuple[AsyncIOMotorDatabase, AsyncIOMotorDatabase, AsyncIOMotorDatabase, AsyncIOMotorDatabase]:
    """The users, institutions and exposures of the scenario: the application, userdata, metrics and CE databases."""
    application_db = await in_memory_application_database
    userdata_db = await in_memory_userdata_database
    metrics_db = await in_memory_metrics_database
    career_explorer_db = await in_memory_career_explorer_database

    await application_db.get_collection(Collections.USER_PREFERENCES).insert_many([
        {"user_id": user_id} for user_id in ("user-a", "user-b", "user-c", "user-d")
    ])
    await userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA).insert_many([
        {"user_id": "user-a", "data": {"institution_name": "Test School"}},
        {"user_id": "user-b", "data": {"institution_name": "Test School"}},
        {"user_id": "user-c", "data": {"institution_name": "Other School"}},
    ])
    await metrics_db.get_collection(Collections.COMPASS_METRICS).insert_many([
        exposure_event("user-a", "CONTROL", ab_test_key=_AB_TEST_KEY, at=_at(9)),
        exposure_event("user-b", "FRIENDLY", ab_test_key=_AB_TEST_KEY, at=_at(9)),
        exposure_event("user-c", "CONTROL", ab_test_key=_AB_TEST_KEY, at=_at(12)),
    ])
    return application_db, userdata_db, metrics_db, career_explorer_db


async def _with_session_based_ab_test(metrics_db: AsyncIOMotorDatabase) -> ABTestArmFilter:
    """Adds an exposure to a session-based A/B test. :return: its arm"""
    await metrics_db.get_collection(Collections.COMPASS_METRICS).insert_one(
        exposure_event("user-a", "SHORT", ab_test_key="lite_flow", session_id=1, at=_at(9)))
    return ABTestArmFilter(ab_test_key="lite_flow", arm="SHORT")


# ------------------------------------------------------------------------------------------------ Job Readiness


@pytest.fixture(scope="function")
async def job_readiness(scenario_dbs) -> tuple[JobReadinessAnalyticsRepository, AsyncIOMotorDatabase]:
    """
    Career Readiness conversations, one per user and module:
      - user-a: CV Development at 10:00, passed; Interview Preparation at 08:00, before their exposure
      - user-b: Cover Letter at 10:00
      - user-c: CV Development at 10:00, before their exposure; Cover Letter at 13:00, passed
      - user-d: CV Development at 10:00, passed
    """
    application_db, userdata_db, metrics_db, _ = await scenario_dbs
    await application_db.get_collection(Collections.CAREER_READINESS_CONVERSATIONS).insert_many([
        _conversation("user-a", _at(10), as_string=True, module_id="cv-development", conversation_id="user-a-cv-development", quiz_passed=True),
        _conversation("user-a", _at(8), module_id="interview-preparation", conversation_id="user-a-interview-preparation", quiz_passed=False),
        _conversation("user-b", _at(10), as_string=True, module_id="cover-letter", conversation_id="user-b-cover-letter", quiz_passed=False),
        _conversation("user-c", _at(10), as_string=True, module_id="cv-development", conversation_id="user-c-cv-development", quiz_passed=False),
        _conversation("user-c", _at(13), module_id="cover-letter", conversation_id="user-c-cover-letter", quiz_passed=True),
        _conversation("user-d", _at(10), as_string=True, module_id="cv-development", conversation_id="user-d-cv-development", quiz_passed=True),
    ])
    return JobReadinessAnalyticsRepository(application_db, userdata_db, metrics_db), metrics_db


def _sub_module(response, module_id: str) -> tuple[int, int]:
    """:return: how many started, and completed, the sub-module"""
    sub_module = next(sub_module for sub_module in response.sub_modules if sub_module.id == module_id)
    return sub_module.started, sub_module.completed


class TestJobReadinessOfAnABTestArm:
    @pytest.mark.asyncio
    async def test_counts_only_the_modules_the_arms_users_started_after_their_exposure(self, job_readiness):
        # GIVEN users exposed to CONTROL, who started modules before and after their exposure
        repository, _ = await job_readiness

        # WHEN Job Readiness is read for CONTROL
        actual = await repository.get_job_readiness(None, _CONTROL)

        # THEN only the modules started after the exposure count: user-a's CV Development and user-c's Cover Letter
        assert _sub_module(actual, "cv-development") == (1, 1)
        assert _sub_module(actual, "cover-letter") == (1, 1)
        assert _sub_module(actual, "interview-preparation") == (0, 0)
        # AND both of CONTROL's users started a module, of the 2 exposed to it
        assert actual.started_percentage == 100.0

    @pytest.mark.asyncio
    async def test_counts_each_arm_apart(self, job_readiness):
        # GIVEN user-b, the only one exposed to FRIENDLY, who started Cover Letter after their exposure
        repository, _ = await job_readiness

        # WHEN Job Readiness is read for FRIENDLY
        actual = await repository.get_job_readiness(None, _FRIENDLY)

        # THEN only user-b's module counts
        assert _sub_module(actual, "cover-letter") == (1, 0)
        assert _sub_module(actual, "cv-development") == (0, 0)
        assert actual.started_percentage == 100.0

    @pytest.mark.asyncio
    async def test_counts_only_the_arms_users_of_the_institutions(self, job_readiness):
        # GIVEN CONTROL's users at two institutions
        repository, _ = await job_readiness

        # WHEN Job Readiness is read for CONTROL at Test School
        actual = await repository.get_job_readiness(["Test School"], _CONTROL)

        # THEN only user-a's module counts
        assert _sub_module(actual, "cv-development") == (1, 1)
        assert _sub_module(actual, "cover-letter") == (0, 0)

    @pytest.mark.asyncio
    async def test_is_empty_for_an_arm_no_one_was_exposed_to(self, job_readiness):
        # GIVEN an arm no one was exposed to
        repository, _ = await job_readiness

        # WHEN Job Readiness is read for it
        actual = await repository.get_job_readiness(None, _NO_ONE_EXPOSED)

        # THEN no one is counted
        assert actual.started_percentage == 0.0
        assert all((sub_module.started, sub_module.completed) == (0, 0) for sub_module in actual.sub_modules)

    @pytest.mark.asyncio
    async def test_rejects_a_session_based_ab_test(self, job_readiness):
        # GIVEN a session-based A/B test
        repository, metrics_db = await job_readiness
        given_arm = await _with_session_based_ab_test(metrics_db)

        # WHEN Job Readiness is read for one of its arms
        # THEN it is rejected: Career Readiness has no conversation session
        with pytest.raises(SessionBasedABTestNotSupportedError):
            await repository.get_job_readiness(None, given_arm)

    @pytest.mark.asyncio
    async def test_counts_everyone_without_an_ab_test_arm(self, job_readiness):
        # GIVEN modules started by exposed and unexposed users
        repository, _ = await job_readiness

        # WHEN Job Readiness is read without an A/B test arm
        actual = await repository.get_job_readiness(None)

        # THEN every module counts
        assert _sub_module(actual, "cv-development") == (3, 2)
        assert actual.started_percentage == 100.0


# ------------------------------------------------------------------------------------------------ Jobs


@pytest.fixture(scope="function")
async def jobs(scenario_dbs) -> tuple[JobsModuleAnalyticsRepository, AsyncIOMotorDatabase]:
    """
    Job matching and listings viewed, each document at the user's latest matching, or view of the listing:
      - user-a: matched at 10:00; viewed job-1 and job-2 at 10:00
      - user-b: viewed job-3 at 08:00, before their exposure
      - user-c: matched at 11:00, before their exposure; viewed job-1 at 13:00
      - user-d: matched and viewed job-1 at 10:00
    """
    application_db, userdata_db, metrics_db, _ = await scenario_dbs
    await metrics_db.get_collection(Collections.COMPASS_METRICS).insert_many([
        _metric_event(EventType.JOB_MATCHES_GENERATED, "user-a", _at(10)),
        _metric_event(EventType.JOB_VIEWED, "user-a", _at(10), job_id="job-1"),
        _metric_event(EventType.JOB_VIEWED, "user-a", _at(10), job_id="job-2"),
        _metric_event(EventType.JOB_VIEWED, "user-b", _at(8), job_id="job-3"),
        _metric_event(EventType.JOB_MATCHES_GENERATED, "user-c", _at(11)),
        _metric_event(EventType.JOB_VIEWED, "user-c", _at(13), job_id="job-1"),
        _metric_event(EventType.JOB_MATCHES_GENERATED, "user-d", _at(10)),
        _metric_event(EventType.JOB_VIEWED, "user-d", _at(10), job_id="job-1"),
    ])
    return JobsModuleAnalyticsRepository(application_db, userdata_db, metrics_db), metrics_db


class TestJobsOfAnABTestArm:
    @pytest.mark.asyncio
    async def test_counts_only_what_the_arms_users_did_after_their_exposure(self, jobs):
        # GIVEN users exposed to CONTROL, matched and viewing listings before and after their exposure
        repository, _ = await jobs

        # WHEN the Jobs engagement is read for CONTROL
        actual = await repository.get_jobs_engagement(None, _CONTROL)

        # THEN only user-a was matched after their exposure, of the 2 exposed to CONTROL
        assert actual["profiles_with_matches"] == 1
        assert actual["profiles_with_matches_percentage"] == 50.0
        # AND user-a viewed 2 listings, and user-c 1, after their exposure
        assert actual["jobs_viewed_per_user"] == 1.5

    @pytest.mark.asyncio
    async def test_leaves_out_what_the_arms_users_did_before_their_exposure(self, jobs):
        # GIVEN user-b, the only one exposed to FRIENDLY, who viewed a listing before their exposure
        repository, _ = await jobs

        # WHEN the Jobs engagement is read for FRIENDLY
        actual = await repository.get_jobs_engagement(None, _FRIENDLY)

        # THEN nothing counts
        assert actual == {"profiles_with_matches": 0, "profiles_with_matches_percentage": 0.0,
                          "jobs_viewed_per_user": 0.0}

    @pytest.mark.asyncio
    async def test_counts_only_the_arms_users_of_the_institutions(self, jobs):
        # GIVEN CONTROL's users at two institutions
        repository, _ = await jobs

        # WHEN the Jobs engagement is read for CONTROL at Other School
        actual = await repository.get_jobs_engagement(["Other School"], _CONTROL)

        # THEN only user-c counts: they viewed a listing, but were matched before their exposure
        assert actual["profiles_with_matches"] == 0
        assert actual["jobs_viewed_per_user"] == 1.0

    @pytest.mark.asyncio
    async def test_rejects_a_session_based_ab_test(self, jobs):
        # GIVEN a session-based A/B test
        repository, metrics_db = await jobs
        given_arm = await _with_session_based_ab_test(metrics_db)

        # WHEN the Jobs engagement is read for one of its arms
        # THEN it is rejected: the Jobs module has no conversation session
        with pytest.raises(SessionBasedABTestNotSupportedError):
            await repository.get_jobs_engagement(None, given_arm)


# ------------------------------------------------------------------------------------------------ Career Explorer


@pytest.fixture(scope="function")
async def career_explorer(scenario_dbs) -> tuple[CareerExplorerModuleRepository, AsyncIOMotorDatabase]:
    """
    Career Explorer conversations, and sector engagement at the user's latest inquiry in the sector:
      - user-a: started at 10:00; asked about Healthcare (a priority sector) 3 times, last at 10:00
      - user-b: started at 10:00; asked about Technology once, at 10:00
      - user-c: started at 10:00, before their exposure; asked about Healthcare twice, last at 11:00, before it too
      - user-d: started at 10:00; asked about Technology twice, last at 10:00
    """
    application_db, userdata_db, metrics_db, career_explorer_db = await scenario_dbs
    await career_explorer_db.get_collection(Collections.CAREER_EXPLORER_CONVERSATIONS).insert_many([
        _conversation("user-a", _at(10)),
        _conversation("user-b", _at(10), as_string=True),
        _conversation("user-c", _at(10)),
        _conversation("user-d", _at(10)),
    ])
    await metrics_db.get_collection(Collections.COMPASS_METRICS).insert_many([
        _metric_event(EventType.SECTOR_ENGAGEMENT, "user-a", _at(10), sector_name="Healthcare", is_priority=True,
                      inquiry_count=3),
        _metric_event(EventType.SECTOR_ENGAGEMENT, "user-b", _at(10), sector_name="Technology", is_priority=False,
                      inquiry_count=1),
        _metric_event(EventType.SECTOR_ENGAGEMENT, "user-c", _at(11), sector_name="Healthcare", is_priority=True,
                      inquiry_count=2),
        _metric_event(EventType.SECTOR_ENGAGEMENT, "user-d", _at(10), sector_name="Technology", is_priority=False,
                      inquiry_count=2),
    ])
    return CareerExplorerModuleRepository(application_db, userdata_db, metrics_db, career_explorer_db), metrics_db


async def _career_explorer_of(repository: CareerExplorerModuleRepository, arm: ABTestArmFilter | None,
                              institution_names: list[str] | None = None) -> dict:
    return await repository.get_career_explorer(start_date=_DAY, end_date=_DAY_END,
                                                institution_names=institution_names, ab_test=arm)


class TestCareerExplorerOfAnABTestArm:
    @pytest.mark.asyncio
    async def test_counts_only_what_the_arms_users_did_after_their_exposure(self, career_explorer):
        # GIVEN users exposed to CONTROL, exploring before and after their exposure
        repository, _ = await career_explorer

        # WHEN Career Explorer is read for CONTROL
        actual = await _career_explorer_of(repository, _CONTROL)

        # THEN only user-a started after their exposure, of the 2 exposed to CONTROL
        assert actual["total_registered_students"] == 2
        assert actual["started"] == {"count": 1, "percentage": 50.0}
        # AND only user-a's sector engagement counts
        assert actual["returned_2_plus"] == {"count": 1, "percentage": 100.0}
        assert actual["priority_sector_users"] == 1
        assert actual["non_priority_sector_users"] == 0
        assert actual["top_sectors"] == [
            {"sector_name": "Healthcare", "is_priority": True, "total_inquiries": 3, "unique_users": 1},
        ]

    @pytest.mark.asyncio
    async def test_counts_each_arm_apart(self, career_explorer):
        # GIVEN user-b, the only one exposed to FRIENDLY
        repository, _ = await career_explorer

        # WHEN Career Explorer is read for FRIENDLY
        actual = await _career_explorer_of(repository, _FRIENDLY)

        # THEN only user-b counts, whose date was stored as a string
        assert actual["total_registered_students"] == 1
        assert actual["started"] == {"count": 1, "percentage": 100.0}
        assert actual["returned_2_plus"] == {"count": 0, "percentage": 0.0}
        assert actual["non_priority_sector_users"] == 1

    @pytest.mark.asyncio
    async def test_counts_only_the_arms_users_of_the_institutions(self, career_explorer):
        # GIVEN CONTROL's users at two institutions
        repository, _ = await career_explorer

        # WHEN Career Explorer is read for CONTROL at Other School
        actual = await _career_explorer_of(repository, _CONTROL, ["Other School"])

        # THEN only user-c is counted, who did everything before their exposure
        assert actual["total_registered_students"] == 1
        assert actual["started"] == {"count": 0, "percentage": 0.0}
        assert actual["top_sectors"] == []

    @pytest.mark.asyncio
    async def test_is_empty_for_an_arm_no_one_was_exposed_to(self, career_explorer):
        # GIVEN an arm no one was exposed to
        repository, _ = await career_explorer

        # WHEN Career Explorer is read for it
        actual = await _career_explorer_of(repository, _NO_ONE_EXPOSED)

        # THEN no one is counted
        assert actual["total_registered_students"] == 0
        assert actual["started"] == {"count": 0, "percentage": 0.0}
        assert actual["top_sectors"] == []

    @pytest.mark.asyncio
    async def test_rejects_a_session_based_ab_test(self, career_explorer):
        # GIVEN a session-based A/B test
        repository, metrics_db = await career_explorer
        given_arm = await _with_session_based_ab_test(metrics_db)

        # WHEN Career Explorer is read for one of its arms
        # THEN it is rejected: Career Explorer has no conversation session
        with pytest.raises(SessionBasedABTestNotSupportedError):
            await _career_explorer_of(repository, given_arm)
