from datetime import timedelta
from typing import Awaitable

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.analytics.ab_tests.repository import ABTestExposureRepository
from app.analytics.ab_tests.test_utils import GIVEN_AB_TEST_KEY, GIVEN_EXPOSED_AT, exposure_event
from app.analytics.ab_tests.types import ABTestArmExposures, ABTestArmFilter, ABTestExposures
from app.metrics.common import hash_metric_value
from app.metrics.constants import EventType
from app.server_dependencies.database_collections import Collections
from common_libs.time_utilities import datetime_to_mongo_date


async def _repository(userdata_db: Awaitable[AsyncIOMotorDatabase], metrics_db: Awaitable[AsyncIOMotorDatabase],
                      events: list[dict]) -> tuple[ABTestExposureRepository, AsyncIOMotorDatabase]:
    """:return: a repository on the databases, with the metric events in them, and the metrics database"""
    metrics = await metrics_db
    await metrics.get_collection(Collections.COMPASS_METRICS).insert_many(events)
    return ABTestExposureRepository(await userdata_db, metrics), metrics


class TestGetABTests:
    @pytest.mark.asyncio
    async def test_counts_the_users_exposed_to_each_arm(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN two users exposed to one arm of an A/B test, and one to the other
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL"),
            exposure_event("user-2", "FRIENDLY"),
            exposure_event("user-3", "FRIENDLY"),
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN the A/B test is listed with the users exposed to each arm
        assert actual == [ABTestExposures(ab_test_key=GIVEN_AB_TEST_KEY, bucket_version=0, unit="user", arms=[
            ABTestArmExposures(arm="CONTROL", exposed_users=1),
            ABTestArmExposures(arm="FRIENDLY", exposed_users=2),
        ])]

    @pytest.mark.asyncio
    async def test_counts_only_the_latest_bucket_version(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN an A/B test whose users were assigned again in a new bucket version
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", bucket_version=0),
            exposure_event("user-2", "CONTROL", bucket_version=0),
            exposure_event("user-1", "FRIENDLY", bucket_version=1),
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN only the exposures of the latest bucket version are counted
        assert actual == [ABTestExposures(ab_test_key=GIVEN_AB_TEST_KEY, bucket_version=1, unit="user",
                                          arms=[ABTestArmExposures(arm="FRIENDLY", exposed_users=1)])]

    @pytest.mark.asyncio
    async def test_counts_a_user_once_per_arm_in_a_session_based_ab_test(self, in_memory_userdata_database,
                                                                        in_memory_metrics_database):
        # GIVEN a user exposed in three sessions: two in one arm, one in the other
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", session_id=1),
            exposure_event("user-1", "CONTROL", session_id=2),
            exposure_event("user-1", "FRIENDLY", session_id=3),
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN the user counts once in each arm they were exposed to
        assert actual == [ABTestExposures(ab_test_key=GIVEN_AB_TEST_KEY, bucket_version=0, unit="session", arms=[
            ABTestArmExposures(arm="CONTROL", exposed_users=1),
            ABTestArmExposures(arm="FRIENDLY", exposed_users=1),
        ])]

    @pytest.mark.asyncio
    async def test_lists_each_ab_test(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN exposures to two A/B tests
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "B", ab_test_key="second"),
            exposure_event("user-1", "A", ab_test_key="first"),
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN both are listed, by key
        assert [ab_test.ab_test_key for ab_test in actual] == ["first", "second"]

    @pytest.mark.asyncio
    async def test_counts_only_the_given_users(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN two users exposed to an arm
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL"),
            exposure_event("user-2", "CONTROL"),
        ])

        # WHEN the A/B tests are read for one of them
        actual = await repository.get_ab_tests({hash_metric_value("user-1")})

        # THEN only that user is counted
        assert actual[0].arms == [ABTestArmExposures(arm="CONTROL", exposed_users=1)]

    @pytest.mark.asyncio
    async def test_takes_the_latest_bucket_version_among_everyone_not_only_the_given_users(
            self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN an A/B test assigned again in a new bucket version, where only another user was exposed so far
        given_old_round_user, given_new_round_user = "user-1", "user-2"
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event(given_old_round_user, "CONTROL", bucket_version=0),
            exposure_event(given_new_round_user, "FRIENDLY", bucket_version=1),
        ])

        # WHEN the A/B tests are read for the user exposed in the old round only
        actual_old_round = await repository.get_ab_tests({hash_metric_value(given_old_round_user)})
        # AND for the user exposed in the new round
        actual_new_round = await repository.get_ab_tests({hash_metric_value(given_new_round_user)})

        # THEN the old round is not reported, as the arm filter would not find them in it
        assert actual_old_round == []
        # AND the new round is
        assert actual_new_round == [ABTestExposures(ab_test_key=GIVEN_AB_TEST_KEY, bucket_version=1, unit="user",
                                                    arms=[ABTestArmExposures(arm="FRIENDLY", exposed_users=1)])]

    @pytest.mark.asyncio
    async def test_reports_one_unit_and_one_entry_per_arm_when_the_unit_changed_without_a_new_bucket_version(
            self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN an A/B test whose unit changed from session to user, in the same bucket version
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", session_id=1, at=GIVEN_EXPOSED_AT),
            exposure_event("user-2", "CONTROL", at=GIVEN_EXPOSED_AT + timedelta(days=1)),
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN the arm is reported once, with all its users, under the unit of the most recent exposure
        assert actual == [ABTestExposures(ab_test_key=GIVEN_AB_TEST_KEY, bucket_version=0, unit="user",
                                          arms=[ABTestArmExposures(arm="CONTROL", exposed_users=2)])]

    @pytest.mark.asyncio
    async def test_lists_nothing_without_exposures(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN no one was exposed to an A/B test, but there are other metric events
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            {"event_type": EventType.CONVERSATION_PHASE.value, "anonymized_user_id": hash_metric_value("user-1")},
        ])

        # WHEN the A/B tests are read
        actual = await repository.get_ab_tests()

        # THEN there are none
        assert actual == []


class TestGetAnonymizedUsersOfInstitutions:
    @pytest.mark.asyncio
    async def test_gives_the_anonymized_ids_of_the_users_of_the_institutions(self, in_memory_userdata_database,
                                                                             in_memory_metrics_database):
        # GIVEN users of two institutions
        userdata_db = await in_memory_userdata_database
        await userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA).insert_many([
            {"user_id": "user-1", "data": {"institution_name": "School A"}},
            {"user_id": "user-2", "data": {"institution_name": "School B"}},
        ])
        repository = ABTestExposureRepository(userdata_db, await in_memory_metrics_database)

        # WHEN the users of one institution are read
        actual = await repository.get_anonymized_users_of_institutions(["School A"])

        # THEN they are its users, anonymized as in the metric events
        assert actual == {hash_metric_value("user-1")}


class TestGetExposedAudience:
    @pytest.mark.asyncio
    async def test_gives_the_users_exposed_to_the_arm_in_the_latest_bucket_version(self, in_memory_userdata_database,
                                                                                    in_memory_metrics_database):
        # GIVEN users exposed to two arms, and a user exposed to the arm in an earlier bucket version only
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", bucket_version=1),
            exposure_event("user-2", "FRIENDLY", bucket_version=1),
            exposure_event("user-3", "CONTROL", bucket_version=0),
        ])

        # WHEN the audience of one arm is read
        actual = await repository.get_exposed_audience(ABTestArmFilter(ab_test_key=GIVEN_AB_TEST_KEY, arm="CONTROL"))

        # THEN it is the users exposed to that arm in the latest bucket version
        assert actual.anonymized_user_ids == {hash_metric_value("user-1")}

    @pytest.mark.asyncio
    async def test_keeps_only_the_given_users(self, in_memory_userdata_database, in_memory_metrics_database):
        # GIVEN two users exposed to an arm
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL"),
            exposure_event("user-2", "CONTROL"),
        ])

        # WHEN the audience of the arm is read for one of them
        actual = await repository.get_exposed_audience(ABTestArmFilter(ab_test_key=GIVEN_AB_TEST_KEY, arm="CONTROL"),
                                                       {hash_metric_value("user-2")})

        # THEN only that user is in it
        assert actual.anonymized_user_ids == {hash_metric_value("user-2")}

    @pytest.mark.asyncio
    async def test_is_no_one_for_an_ab_test_without_exposures(self, in_memory_userdata_database,
                                                              in_memory_metrics_database):
        # GIVEN users exposed to another A/B test
        repository, _ = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", ab_test_key="other"),
        ])

        # WHEN the audience of an A/B test without exposures is read
        actual = await repository.get_exposed_audience(ABTestArmFilter(ab_test_key=GIVEN_AB_TEST_KEY, arm="CONTROL"))

        # THEN no one is in it
        assert actual.anonymized_user_ids == frozenset()

    @pytest.mark.asyncio
    async def test_stages_keep_only_the_events_from_the_exposure_on(self, in_memory_userdata_database,
                                                                    in_memory_metrics_database):
        # GIVEN a user exposed to an arm, with an event before and after their exposure,
        # and a user exposed to the other arm, with an event after theirs
        before, after = GIVEN_EXPOSED_AT - timedelta(minutes=1), GIVEN_EXPOSED_AT + timedelta(minutes=1)
        events = [
            {"event_type": EventType.CONVERSATION_PHASE.value, "anonymized_user_id": hash_metric_value(user_id),
             "anonymized_session_id": None, "timestamp": datetime_to_mongo_date(at), "name": name}
            for user_id, at, name in [("user-1", before, "before"), ("user-1", after, "after"), ("user-2", after, "other")]
        ]
        repository, metrics_db = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL"),
            exposure_event("user-2", "FRIENDLY"),
            *events,
        ])
        audience = await repository.get_exposed_audience(ABTestArmFilter(ab_test_key=GIVEN_AB_TEST_KEY, arm="CONTROL"))

        # WHEN the events are filtered with the audience's stages
        actual = await metrics_db.get_collection(Collections.COMPASS_METRICS).aggregate([
            {"$match": {"event_type": EventType.CONVERSATION_PHASE.value}},
            *audience.pipeline_stages,
        ]).to_list(length=None)

        # THEN only the event of the user in the arm, after their exposure, is kept, as it was
        assert [event["name"] for event in actual] == ["after"]
        assert set(actual[0]) == set(events[1])

    @pytest.mark.asyncio
    async def test_stages_keep_only_the_sessions_in_the_arm_of_a_session_based_ab_test(self, in_memory_userdata_database,
                                                                                       in_memory_metrics_database):
        # GIVEN a user with one session in each arm of a session-based A/B test, and an event in each
        after = GIVEN_EXPOSED_AT + timedelta(minutes=1)
        repository, metrics_db = await _repository(in_memory_userdata_database, in_memory_metrics_database, [
            exposure_event("user-1", "CONTROL", session_id=1),
            exposure_event("user-1", "FRIENDLY", session_id=2),
            *[{"event_type": EventType.CONVERSATION_PHASE.value, "anonymized_user_id": hash_metric_value("user-1"),
               "anonymized_session_id": hash_metric_value(str(session_id)), "timestamp": datetime_to_mongo_date(after),
               "session": session_id}
              for session_id in (1, 2)],
        ])
        audience = await repository.get_exposed_audience(ABTestArmFilter(ab_test_key=GIVEN_AB_TEST_KEY, arm="CONTROL"))

        # WHEN the events are filtered with the audience's stages
        actual = await metrics_db.get_collection(Collections.COMPASS_METRICS).aggregate([
            {"$match": {"event_type": EventType.CONVERSATION_PHASE.value}},
            *audience.pipeline_stages,
        ]).to_list(length=None)

        # THEN only the event of the session in the arm is kept
        assert [event["session"] for event in actual] == [1]
