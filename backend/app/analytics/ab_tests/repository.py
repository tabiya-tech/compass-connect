"""
Reads the A/B test exposures (`AB_TEST_EXPOSURE` metric events, the first per user, or per session) for analytics: which
A/B tests users were exposed to, and which users, from when, to limit other analytics to one arm.
"""

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict, Field

from app.analytics.ab_tests.types import ABTestArmExposures, ABTestArmFilter, ABTestExposures
from app.metrics.common import hash_metric_value
from app.metrics.constants import EventType
from app.server_dependencies.database_collections import Collections
from app.server_dependencies.db_dependencies import CompassDBProvider

_EXPOSURE = EventType.AB_TEST_EXPOSURE.value
_EXPOSURE_FIELD = "_ab_test_exposure"


class SessionBasedABTestNotSupportedError(Exception):
    """A session-based A/B test filters an analytics view whose data has no conversation session."""

    def __init__(self, ab_test_key: str):
        super().__init__(f"{ab_test_key} is session-based: it cannot filter a view without conversation sessions")


class ExposedAudience(BaseModel):
    """The users exposed to an arm of an A/B test, and how to keep only the metric events after their exposure."""

    model_config = ConfigDict(frozen=True)

    unit: Literal["user", "session"] = "user"
    """
    unit - what the A/B test assigns arms to, in its latest bucket version
    """
    anonymized_user_ids: frozenset[str]
    """
    anonymized_user_ids - the users exposed to the arm (within the institution scope, if any)
    """
    exposed_at: dict[str, datetime] = Field(default_factory=dict)
    """
    exposed_at - each exposed user's (anonymized id) first exposure to the arm
    """
    pipeline_stages: list[dict[str, Any]]
    """
    pipeline_stages - aggregation stages for metric_events, to add after a $match: they keep only the events from the
    exposure of their user (or, in a session-based A/B test, their session) on. They read the event's `timestamp`,
    `anonymized_user_id` and `anonymized_session_id`, so they also work on grouped documents that keep those fields
    """

    def require_user_based(self, ab_test_key: str) -> None:
        """
        For views whose data has no conversation session, so can only be split by user.
        :raises SessionBasedABTestNotSupportedError: if the A/B test is session-based
        """
        if self.unit == "session":
            raise SessionBasedABTestNotSupportedError(ab_test_key)

    def is_after_exposure(self, user_id: str, at: datetime | str | None) -> bool:
        """
        For data keyed by the (not anonymized) user id, outside metric_events.
        :param user_id: the user, as the application stores them
        :param at: when the user did something: a datetime, naive ones in UTC, or an ISO string
        :return: whether the user is exposed to the arm, and did it at or after their first exposure
        """
        exposed_at = self.exposed_at.get(hash_metric_value(user_id))
        if exposed_at is None or at is None:
            return False
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        return _as_utc(at) >= exposed_at


def _as_utc(value: datetime) -> datetime:
    """Mongo returns its dates naive, in UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class ABTestExposureRepository:
    """Reads the A/B test exposures, and the users of institutions as the exposures identify them."""

    def __init__(self, userdata_db: AsyncIOMotorDatabase[dict[str, Any]], metrics_db: AsyncIOMotorDatabase[dict[str, Any]]):
        self._plain_data_collection = userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA)
        self._metrics_collection = metrics_db.get_collection(Collections.COMPASS_METRICS)

    async def get_anonymized_users_of_institutions(self, institution_names: list[str]) -> set[str]:
        """:return: the anonymized ids of the users of the institutions, as metric events have them"""
        documents = await self._plain_data_collection.find(
            {"data.institution_name": {"$in": institution_names}}, {"user_id": 1}).to_list(length=None)
        return {hash_metric_value(document["user_id"]) for document in documents if document.get("user_id")}

    async def _latest_bucket_versions(self, ab_test_key: str | None = None) -> dict[str, tuple[int, str]]:
        """
        :param ab_test_key: the A/B test, or None for every A/B test
        :return: each A/B test's latest bucket version, among everyone's exposures, and its unit then. Should the unit
                 have changed without a new bucket version, it is that of the most recent exposure
        """
        match: dict[str, Any] = {"event_type": _EXPOSURE}
        if ab_test_key is not None:
            match["ab_test_key"] = ab_test_key
        rows = await self._metrics_collection.aggregate([
            {"$match": match},
            {"$sort": {"bucket_version": -1, "timestamp": -1}},
            {"$group": {"_id": "$ab_test_key", "bucket_version": {"$first": "$bucket_version"}, "unit": {"$first": "$unit"}}},
        ]).to_list(length=None)
        return {row["_id"]: (row["bucket_version"], row["unit"]) for row in rows}

    async def get_ab_tests(self, anonymized_user_ids: set[str] | None = None) -> list[ABTestExposures]:
        """
        :param anonymized_user_ids: the users to count, or None for everyone
        :return: each A/B test the users were exposed to, with the users exposed to each arm, in its latest bucket
                 version (the latest among everyone's exposures, so the users in scope are counted where the A/B test
                 is now, as get_exposed_audience counts them)
        """
        latest = await self._latest_bucket_versions()
        if not latest:
            return []

        match: dict[str, Any] = {
            "event_type": _EXPOSURE,
            "$or": [{"ab_test_key": key, "bucket_version": version} for key, (version, _) in latest.items()],
        }
        if anonymized_user_ids is not None:
            match["anonymized_user_id"] = {"$in": list(anonymized_user_ids)}
        rows = await self._metrics_collection.aggregate([
            {"$match": match},
            # a user exposed in several sessions of a session-based A/B test counts once per arm
            {"$group": {"_id": {"ab_test_key": "$ab_test_key", "arm": "$arm", "user": "$anonymized_user_id"}}},
            {"$group": {"_id": {"ab_test_key": "$_id.ab_test_key", "arm": "$_id.arm"}, "exposed_users": {"$sum": 1}}},
        ]).to_list(length=None)

        arms: dict[str, list[ABTestArmExposures]] = defaultdict(list)
        for row in rows:
            arms[row["_id"]["ab_test_key"]].append(
                ABTestArmExposures(arm=row["_id"]["arm"], exposed_users=row["exposed_users"]))

        return [ABTestExposures(ab_test_key=key, bucket_version=latest[key][0], unit=latest[key][1],
                                arms=sorted(arms[key], key=lambda arm: arm.arm))
                for key in sorted(arms)]

    async def get_exposed_audience(self, arm_filter: ABTestArmFilter,
                                   anonymized_user_ids: set[str] | None = None) -> ExposedAudience:
        """
        :param arm_filter: the arm of the A/B test, in its latest bucket version
        :param anonymized_user_ids: the users in scope, or None for everyone
        :return: the users in scope exposed to the arm. No one, if the A/B test or arm has no exposures
        """
        latest = (await self._latest_bucket_versions(arm_filter.ab_test_key)).get(arm_filter.ab_test_key)
        if latest is None:
            return ExposedAudience(anonymized_user_ids=frozenset(), pipeline_stages=[])
        bucket_version, unit = latest

        exposure_match: dict[str, Any] = {"event_type": _EXPOSURE, "ab_test_key": arm_filter.ab_test_key,
                                          "bucket_version": bucket_version, "arm": arm_filter.arm}
        user_match = dict(exposure_match)
        if anonymized_user_ids is not None:
            user_match["anonymized_user_id"] = {"$in": list(anonymized_user_ids)}
        users = await self._metrics_collection.aggregate([
            {"$match": user_match},
            {"$group": {"_id": "$anonymized_user_id", "exposed_at": {"$min": "$timestamp"}}},
        ]).to_list(length=None)

        return ExposedAudience(unit=unit, anonymized_user_ids=frozenset(user["_id"] for user in users),
                               exposed_at={user["_id"]: _as_utc(user["exposed_at"]) for user in users},
                               pipeline_stages=_after_exposure_stages(exposure_match, by_session=unit == "session"))


def _after_exposure_stages(exposure_match: dict[str, Any], *, by_session: bool) -> list[dict[str, Any]]:
    same_unit: list[dict[str, Any]] = [{"$eq": ["$anonymized_user_id", "$$user"]}]
    if by_session:
        same_unit.append({"$eq": ["$anonymized_session_id", "$$session"]})
    return [
        {"$lookup": {
            "from": Collections.COMPASS_METRICS,
            "let": {"user": "$anonymized_user_id", "session": "$anonymized_session_id"},
            "pipeline": [
                {"$match": {**exposure_match, "$expr": {"$and": same_unit}}},
                {"$project": {"_id": 0, "timestamp": 1}},
                {"$limit": 1},
            ],
            "as": _EXPOSURE_FIELD,
        }},
        # without an exposure, the event's user (or session) is not in the arm
        {"$match": {f"{_EXPOSURE_FIELD}.0": {"$exists": True}}},
        {"$match": {"$expr": {"$gte": ["$timestamp", {"$first": f"${_EXPOSURE_FIELD}.timestamp"}]}}},
        {"$unset": _EXPOSURE_FIELD},
    ]


async def get_ab_test_exposure_repository(
        userdata_db: AsyncIOMotorDatabase[dict[str, Any]] = Depends(CompassDBProvider.get_userdata_db),
        metrics_db: AsyncIOMotorDatabase[dict[str, Any]] = Depends(CompassDBProvider.get_metrics_db),
) -> ABTestExposureRepository:
    """FastAPI dependency: the A/B test exposure repository."""
    return ABTestExposureRepository(userdata_db, metrics_db)
