import hashlib
import logging
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.analytics.ab_tests.repository import ABTestExposureRepository, ExposedAudience
from app.analytics.ab_tests.types import ABTestArmFilter
from app.analytics.modules.types import JobReadinessResponse, SubModuleProgress
from app.analytics.stats.repository import DashboardStatsRepository
from app.career_readiness.module_loader import get_module_registry
from app.metrics.constants import EventType
from app.server_dependencies.database_collections import Collections
from app.server_dependencies.db_dependencies import CompassDBProvider
from common_libs.time_utilities import datetime_to_mongo_date

logger = logging.getLogger(__name__)

PLAIN_DATA_SCHOOL_KEY = "institution_name"

_EXPERIENCES_OR_LATER = ["COLLECT_EXPERIENCES", "DIVE_IN", "CHECKOUT", "ENDED"]
_SKILLS_OR_LATER = ["DIVE_IN", "CHECKOUT", "ENDED"]

# A full day — the cutoff between "same sitting" and "resumed later"
_MAX_REALISTIC_COMPLETION_MINUTES = 24 * 60

_DATE_FORMAT_BY_GRANULARITY = {
    "day": "%Y-%m-%d",
    "week": "%G-W%V",  # ISO week-year + week number
    "month": "%Y-%m",
}


def _anonymize(user_id: str) -> str:
    return hashlib.md5(user_id.encode(), usedforsecurity=False).hexdigest()


def _bucket_labels(start_date: datetime, end_date: datetime, granularity: str) -> list[str]:
    """Generate every bucket label in [start_date, end_date], so buckets with no events still appear as zeros."""
    labels: list[str] = []
    if granularity == "day":
        current = start_date
        while current <= end_date:
            labels.append(current.strftime("%Y-%m-%d"))
            current += timedelta(days=1)
    elif granularity == "week":
        current = start_date - timedelta(days=start_date.weekday())  # align to Monday
        seen: set[str] = set()
        while current <= end_date:
            iso_year, iso_week, _ = current.isocalendar()
            label = f"{iso_year}-W{iso_week:02d}"
            if label not in seen:
                seen.add(label)
                labels.append(label)
            current += timedelta(days=7)
    else:  # month
        current = start_date.replace(day=1)
        while current <= end_date:
            labels.append(current.strftime("%Y-%m"))
            current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    return labels


class ModuleAnalyticsRepository:
    """
    Build Your Profile adoption summary and time series, aggregated from metric_events:
    started/completed come from ConversationPhaseEvent, downloads from CV_DOWNLOADED.

    Filtered by an A/B test arm, it counts only the users exposed to the arm, and only their events from their first
    exposure on (in a session-based A/B test, the events of the sessions in the arm). The average completion time then
    only counts the sessions that started after the exposure.
    """

    def __init__(
        self,
        application_db: AsyncIOMotorDatabase,
        userdata_db: AsyncIOMotorDatabase,
        metrics_db: AsyncIOMotorDatabase,
    ):
        self._stats = DashboardStatsRepository(application_db, userdata_db, metrics_db)
        self._plain_data_collection = userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA)
        self._metrics_collection = metrics_db.get_collection(Collections.COMPASS_METRICS)
        self._ab_tests = ABTestExposureRepository(userdata_db, metrics_db)

    async def _resolve_user_ids(self, institution_names: list[str]) -> list[str]:
        ppd = await self._plain_data_collection.find(
            {f"data.{PLAIN_DATA_SCHOOL_KEY}": {"$in": institution_names}}, {"user_id": 1}
        ).to_list(length=None)
        return [d["user_id"] for d in ppd if d.get("user_id")]

    async def _count_total_users(self, institution_names: list[str] | None) -> int:
        if not institution_names:
            return await self._stats.count_total_users(None)
        return sum([await self._stats.count_total_users(name) for name in institution_names])

    @staticmethod
    def _empty_response(labels: list[str]) -> dict:
        return {
            "summary": {
                "started_users": 0,
                "started_percentage": 0.0,
                "completed_users": 0,
                "avg_completion_minutes": 0.0,
            },
            "series": [
                {"label": label, "started": 0, "completed": 0, "skills_reports_generated": 0, "skills_reports_downloaded": 0}
                for label in labels
            ],
            "phases": [
                {"id": "intro", "reached": 0},
                {"id": "experiences", "reached": 0},
                {"id": "skills", "reached": 0},
                {"id": "completed", "reached": 0},
            ],
        }

    async def get_build_your_profile(
        self,
        *,
        start_date: datetime,
        end_date: datetime,
        granularity: str = "day",
        institution_names: list[str] | None = None,
        ab_test: ABTestArmFilter | None = None,
    ) -> dict:
        labels = _bucket_labels(start_date, end_date, granularity)

        # None means everyone
        anonymized_user_ids: set[str] | None = None
        if institution_names:
            anonymized_user_ids = {_anonymize(uid) for uid in await self._resolve_user_ids(institution_names)}
        after_exposure: list[dict[str, Any]] = []
        if ab_test is not None:
            audience = await self._ab_tests.get_exposed_audience(ab_test, anonymized_user_ids)
            anonymized_user_ids = set(audience.anonymized_user_ids)
            after_exposure = audience.pipeline_stages
        if anonymized_user_ids is not None and not anonymized_user_ids:
            return self._empty_response(labels)
        anon_filter = {"$in": list(anonymized_user_ids)} if anonymized_user_ids is not None else None

        # filtered by an A/B test arm, the share is of the users exposed to it
        if ab_test is not None and anonymized_user_ids is not None:
            total_users = len(anonymized_user_ids)
        else:
            total_users = await self._count_total_users(institution_names)

        date_format = _DATE_FORMAT_BY_GRANULARITY[granularity]
        start_mongo = datetime_to_mongo_date(start_date)
        end_mongo = datetime_to_mongo_date(end_date)

        phase_match: dict = {
            "timestamp": {"$gte": start_mongo, "$lte": end_mongo},
            "event_type": EventType.CONVERSATION_PHASE.value,
        }
        if anon_filter is not None:
            phase_match["anonymized_user_id"] = anon_filter
        ended_match = {**phase_match, "phase": "ENDED"}

        download_match: dict = {
            "timestamp": {"$gte": start_mongo, "$lte": end_mongo},
            "event_type": EventType.CV_DOWNLOADED.value,
        }
        if anon_filter is not None:
            download_match["anonymized_user_id"] = anon_filter

        started_by_bucket = await self._distinct_users_per_bucket(phase_match, after_exposure, date_format)
        completed_by_bucket = await self._count_per_bucket(ended_match, after_exposure, date_format)
        downloads_by_bucket = await self._count_per_bucket(download_match, after_exposure, date_format)

        series = [
            {
                "label": label,
                "started": started_by_bucket.get(label, 0),
                "completed": completed_by_bucket.get(label, 0),
                "skills_reports_generated": completed_by_bucket.get(label, 0),
                "skills_reports_downloaded": downloads_by_bucket.get(label, 0),
            }
            for label in labels
        ]

        started_users = await self._count_distinct_users(phase_match, after_exposure)
        completed_users = await self._count_distinct_users(ended_match, after_exposure)
        reached_experiences = await self._count_distinct_users(
            {**phase_match, "phase": {"$in": _EXPERIENCES_OR_LATER}}, after_exposure)
        reached_skills = await self._count_distinct_users({**phase_match, "phase": {"$in": _SKILLS_OR_LATER}}, after_exposure)
        avg_minutes = await self._completion_minutes(phase_match, after_exposure)

        return {
            "summary": {
                "started_users": started_users,
                "started_percentage": (started_users / total_users * 100) if total_users else 0.0,
                "completed_users": completed_users,
                "avg_completion_minutes": avg_minutes,
            },
            "series": series,
            "phases": [
                {"id": "intro", "reached": started_users},
                {"id": "experiences", "reached": reached_experiences},
                {"id": "skills", "reached": reached_skills},
                {"id": "completed", "reached": completed_users},
            ],
        }

    async def _count_per_bucket(self, match: dict, after_exposure: list[dict[str, Any]], date_format: str) -> dict[str, int]:
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$addFields": {"date_str": {"$dateToString": {"format": date_format, "date": "$timestamp"}}}},
            {"$group": {"_id": "$date_str", "count": {"$sum": 1}}},
        ]
        results = await self._metrics_collection.aggregate(pipeline).to_list(length=None)
        return {r["_id"]: r["count"] for r in results}

    async def _distinct_users_per_bucket(self, match: dict, after_exposure: list[dict[str, Any]],
                                         date_format: str) -> dict[str, int]:
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$addFields": {"date_str": {"$dateToString": {"format": date_format, "date": "$timestamp"}}}},
            {"$group": {"_id": "$date_str", "users": {"$addToSet": "$anonymized_user_id"}}},
            {"$project": {"_id": 1, "count": {"$size": "$users"}}},
        ]
        results = await self._metrics_collection.aggregate(pipeline).to_list(length=None)
        return {r["_id"]: r["count"] for r in results}

    async def _count_distinct_users(self, match: dict, after_exposure: list[dict[str, Any]]) -> int:
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$group": {"_id": "$anonymized_user_id"}},
            {"$count": "total"},
        ]
        result = await self._metrics_collection.aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _completion_minutes(self, phase_match: dict, after_exposure: list[dict[str, Any]]) -> float:
        """
        Per anonymized_session_id: minutes from the first phase event to the ENDED event, for
        sessions completed within a day — see _MAX_REALISTIC_COMPLETION_MINUTES. completed_users
        counts every ENDED session regardless; only this average excludes the longer outliers.
        Filtered by an A/B test arm, only sessions that started after the exposure count — by when they really started,
        which may be before the date range.
        """
        pipeline = [
            {"$match": phase_match},
            {
                "$group": {
                    "_id": "$anonymized_session_id",
                    "first_ts": {"$min": "$timestamp"},
                    "anonymized_user_id": {"$first": "$anonymized_user_id"},
                    "anonymized_session_id": {"$first": "$anonymized_session_id"},
                    "ended_ts": {"$max": {"$cond": [{"$eq": ["$phase", "ENDED"]}, "$timestamp", None]}},
                }
            },
            {"$match": {"ended_ts": {"$ne": None}}},
            *(self._session_start_stages() + after_exposure if after_exposure else []),
            {"$project": {"duration_minutes": {"$divide": [{"$subtract": ["$ended_ts", "$first_ts"]}, 60000]}}},
            {"$match": {"duration_minutes": {"$lte": _MAX_REALISTIC_COMPLETION_MINUTES}}},
        ]
        results = await self._metrics_collection.aggregate(pipeline).to_list(length=None)
        durations = [r["duration_minutes"] for r in results]
        return statistics.mean(durations) if durations else 0.0


    @staticmethod
    def _session_start_stages() -> list[dict[str, Any]]:
        """
        Sets each session's `timestamp` to its first phase event, in or out of the date range, as an event's
        `timestamp`, so the A/B test stages check when the session really started against the exposure.
        """
        return [
            {"$lookup": {
                "from": Collections.COMPASS_METRICS,
                "let": {"session": "$anonymized_session_id"},
                "pipeline": [
                    {"$match": {"event_type": EventType.CONVERSATION_PHASE.value,
                                "$expr": {"$eq": ["$anonymized_session_id", "$$session"]}}},
                    {"$group": {"_id": None, "timestamp": {"$min": "$timestamp"}}},
                ],
                "as": "_session_start",
            }},
            {"$set": {"timestamp": {"$first": "$_session_start.timestamp"}}},
            {"$unset": "_session_start"},
        ]


async def get_module_analytics_repository(
    application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
    userdata_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_userdata_db),
    metrics_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_metrics_db),
) -> ModuleAnalyticsRepository:
    return ModuleAnalyticsRepository(application_db, userdata_db, metrics_db)


class JobReadinessAnalyticsRepository:
    """
    Job Readiness (Career Readiness) progress, from career_readiness_conversations: one per user and module.

    Filtered by an A/B test arm, it counts only the users exposed to the arm, and only the conversations they started
    from their first exposure on. Career Readiness has no conversation session, so only user-based A/B tests apply.
    """

    def __init__(self, application_db: AsyncIOMotorDatabase, userdata_db: AsyncIOMotorDatabase,
                 metrics_db: AsyncIOMotorDatabase[dict[str, Any]]):
        self._application_db = application_db
        self._userdata_db = userdata_db
        self._ab_tests = ABTestExposureRepository(userdata_db, metrics_db)

    async def _resolve_user_ids(self, institution_names: Optional[list[str]]) -> Optional[set[str]]:
        if not institution_names:
            return None

        filter_expr: dict
        if len(institution_names) == 1:
            filter_expr = {"data.institution_name": {"$eq": institution_names[0]}}
        else:
            filter_expr = {"data.institution_name": {"$in": institution_names}}

        docs = await self._userdata_db.get_collection(
            Collections.PLAIN_PERSONAL_DATA
        ).find(filter_expr, {"user_id": 1}).to_list(length=None)
        return {d["user_id"] for d in docs if d.get("user_id")}

    async def _count_registered_users(self, user_ids: Optional[set[str]]) -> int:
        if user_ids is not None:
            return len(user_ids)
        return await self._application_db.get_collection(
            Collections.USER_PREFERENCES
        ).count_documents({})

    async def _get_per_module_stats(self, user_ids: Optional[set[str]]) -> list[dict]:
        pipeline: list[dict] = []
        if user_ids is not None:
            pipeline.append({"$match": {"user_id": {"$in": list(user_ids)}}})
        pipeline.append({
            "$group": {
                "_id": "$module_id",
                "started_count": {"$sum": 1},
                "completed_count": {
                    "$sum": {"$cond": [{"$eq": ["$quiz_passed", True]}, 1, 0]}
                },
            }
        })
        return await self._application_db.get_collection(
            Collections.CAREER_READINESS_CONVERSATIONS
        ).aggregate(pipeline).to_list(length=None)

    async def _count_users_who_started_any(self, user_ids: Optional[set[str]]) -> int:
        pipeline: list[dict] = []
        if user_ids is not None:
            pipeline.append({"$match": {"user_id": {"$in": list(user_ids)}}})
        pipeline.extend([
            {"$group": {"_id": "$user_id"}},
            {"$count": "total"},
        ])
        result = await self._application_db.get_collection(
            Collections.CAREER_READINESS_CONVERSATIONS
        ).aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _get_stats_after_exposure(self, user_ids: Optional[set[str]],
                                        audience: ExposedAudience) -> tuple[int, list[dict[str, Any]]]:
        """:return: the users who started a module after their exposure, and the per-module stats of those modules"""
        match: dict[str, Any] = {} if user_ids is None else {"user_id": {"$in": list(user_ids)}}
        conversations = await self._application_db.get_collection(
            Collections.CAREER_READINESS_CONVERSATIONS
        ).find(match, {"_id": 0, "user_id": 1, "module_id": 1, "quiz_passed": 1, "created_at": 1}).to_list(length=None)
        conversations = [conversation for conversation in conversations
                         if conversation.get("user_id")
                         and audience.is_after_exposure(conversation["user_id"], conversation.get("created_at"))]

        module_stats: dict[str, dict[str, Any]] = {}
        for conversation in conversations:
            module_id = conversation.get("module_id")
            stats = module_stats.setdefault(module_id, {"_id": module_id, "started_count": 0, "completed_count": 0})
            stats["started_count"] += 1
            stats["completed_count"] += 1 if conversation.get("quiz_passed") is True else 0
        users_started = len({conversation["user_id"] for conversation in conversations})
        return users_started, list(module_stats.values())

    async def get_job_readiness(self, institution_names: Optional[list[str]],
                                ab_test: ABTestArmFilter | None = None) -> JobReadinessResponse:
        """
        :raises SessionBasedABTestNotSupportedError: if ab_test is a session-based A/B test
        """
        user_ids = await self._resolve_user_ids(institution_names)
        if ab_test is None:
            total_users = await self._count_registered_users(user_ids)
            users_started = await self._count_users_who_started_any(user_ids)
            module_stats = await self._get_per_module_stats(user_ids)
        else:
            anonymized_user_ids = {_anonymize(uid) for uid in user_ids} if user_ids is not None else None
            audience = await self._ab_tests.get_exposed_audience(ab_test, anonymized_user_ids)
            audience.require_user_based(ab_test.ab_test_key)
            # the share is of the users exposed to the arm
            total_users = len(audience.anonymized_user_ids)
            users_started, module_stats = await self._get_stats_after_exposure(user_ids, audience)

        started_percentage = round(users_started / total_users * 100, 1) if total_users > 0 else 0.0

        module_stats_by_id = {m["_id"]: m for m in module_stats}

        registry = get_module_registry()
        sub_modules = [
            SubModuleProgress(
                id=module.id,
                name=module.title,
                started=module_stats_by_id.get(module.id, {}).get("started_count", 0),
                completed=module_stats_by_id.get(module.id, {}).get("completed_count", 0),
            )
            for module in registry.get_all_modules()
        ]

        return JobReadinessResponse(
            started_percentage=started_percentage,
            sub_modules=sub_modules,
        )


class CareerExplorerModuleRepository:
    def __init__(
        self,
        application_db: AsyncIOMotorDatabase,
        userdata_db: AsyncIOMotorDatabase,
        metrics_db: AsyncIOMotorDatabase,
        career_explorer_db: AsyncIOMotorDatabase,
    ):
        self._prefs = application_db.get_collection(Collections.USER_PREFERENCES)
        self._plain_data = userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA)
        self._metrics = metrics_db.get_collection(Collections.COMPASS_METRICS)
        self._ce_conversations = career_explorer_db.get_collection(Collections.CAREER_EXPLORER_CONVERSATIONS)
        self._ab_tests = ABTestExposureRepository(userdata_db, metrics_db)

    async def _resolve_user_ids(self, institution_names: Optional[list[str]]) -> Optional[set[str]]:
        """The user_ids in scope, or None for "every institution" — the contract the other repos here use."""
        if not institution_names:
            return None
        docs = await self._plain_data.find(
            {f"data.{PLAIN_DATA_SCHOOL_KEY}": {"$in": institution_names}}, {"user_id": 1}
        ).to_list(length=None)
        return {d["user_id"] for d in docs if d.get("user_id")}

    @staticmethod
    def _started_within(start_date: datetime, end_date: datetime) -> dict:
        return {
            "$or": [
                {"created_at": {"$gte": datetime_to_mongo_date(start_date), "$lte": datetime_to_mongo_date(end_date)}},
                {
                    "created_at": {
                        "$gte": start_date.astimezone(timezone.utc).isoformat(),
                        "$lte": end_date.astimezone(timezone.utc).isoformat(),
                    }
                },
            ]
        }

    @staticmethod
    def _engagement_match(start_date: datetime, end_date: datetime, anon_ids: Optional[list[str]]) -> dict:
        match: dict = {
            "event_type": {"$eq": EventType.SECTOR_ENGAGEMENT.value},
            "timestamp": {"$gte": datetime_to_mongo_date(start_date), "$lte": datetime_to_mongo_date(end_date)},
        }
        if anon_ids is not None:
            match["anonymized_user_id"] = {"$in": anon_ids}
        return match

    async def _count_registered_students(self, user_ids: Optional[set[str]]) -> int:
        if user_ids is not None:
            return len(user_ids)
        return await self._prefs.count_documents({})

    async def _count_started_users(
        self, user_ids: Optional[set[str]], start_date: datetime, end_date: datetime,
        audience: ExposedAudience | None = None,
    ) -> int:
        """:param audience: if given, only the conversations its users started from their exposure on count"""
        pipeline: list[dict] = []
        if user_ids is not None:
            pipeline.append({"$match": {"user_id": {"$in": list(user_ids)}}})
        pipeline.append({"$match": self._started_within(start_date, end_date)})
        if audience is not None:
            conversations = await self._ce_conversations.aggregate(
                [*pipeline, {"$project": {"_id": 0, "user_id": 1, "created_at": 1}}]).to_list(length=None)
            return len({conversation["user_id"] for conversation in conversations
                        if conversation.get("user_id")
                        and audience.is_after_exposure(conversation["user_id"], conversation.get("created_at"))})
        pipeline.extend([
            {"$group": {"_id": "$user_id"}},
            {"$match": {"_id": {"$ne": None}}},
            {"$count": "total"},
        ])
        result = await self._ce_conversations.aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _count_returned_users(self, match: dict, after_exposure: list[dict[str, Any]]) -> int:
        pipeline = [
            {"$match": match},
            *after_exposure,
            # A SECTOR_ENGAGEMENT document always means at least one inquiry, even where a legacy
            # document predates the counter.
            {"$group": {"_id": "$anonymized_user_id", "total_inquiries": {"$sum": {"$ifNull": ["$inquiry_count", 1]}}}},
            {"$match": {"total_inquiries": {"$gte": 2}}},
            {"$count": "total"},
        ]
        result = await self._metrics.aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _count_users_by_priority(self, match: dict, after_exposure: list[dict[str, Any]], *,
                                       is_priority: bool) -> int:
        priority_match = {"is_priority": True} if is_priority else {"is_priority": {"$ne": True}}
        pipeline = [
            {"$match": {**match, **priority_match}},
            *after_exposure,
            {"$group": {"_id": "$anonymized_user_id"}},
            {"$count": "total"},
        ]
        result = await self._metrics.aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _sector_stats(self, match: dict, after_exposure: list[dict[str, Any]]) -> list[dict]:
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$group": {
                "_id": "$sector_name",
                "is_priority": {"$first": "$is_priority"},
                "total_inquiries": {"$sum": {"$ifNull": ["$inquiry_count", 1]}},
                "unique_users": {"$addToSet": "$anonymized_user_id"},
            }},
            {"$project": {
                "_id": 0,
                "sector_name": "$_id",
                "is_priority": {"$ifNull": ["$is_priority", False]},
                "total_inquiries": 1,
                "unique_users": {"$size": "$unique_users"},
            }},
            {"$sort": {"total_inquiries": -1}},
        ]
        return await self._metrics.aggregate(pipeline).to_list(length=None)

    @staticmethod
    def _empty_response() -> dict:
        return {
            "total_registered_students": 0,
            "started": {"count": 0, "percentage": 0.0},
            "returned_2_plus": {"count": 0, "percentage": 0.0},
            "priority_sector_users": 0,
            "non_priority_sector_users": 0,
            "top_sectors": [],
        }

    async def get_career_explorer(
        self,
        *,
        start_date: datetime,
        end_date: datetime,
        institution_names: Optional[list[str]] = None,
        ab_test: ABTestArmFilter | None = None,
    ) -> dict:
        """
        Filtered by an A/B test arm, it counts only the users exposed to the arm: the conversations they started, and
        their sector engagement, from their first exposure on. A sector engagement document keeps a user's latest
        inquiry in the sector, so it counts if that inquiry was after the exposure. Career Explorer has no conversation
        session, so only user-based A/B tests apply.

        :raises SessionBasedABTestNotSupportedError: if ab_test is a session-based A/B test
        """
        user_ids = await self._resolve_user_ids(institution_names)
        # An institution filter matching nobody is a real, empty answer — not "everyone".
        if user_ids is not None and not user_ids:
            return self._empty_response()

        anon_ids = [_anonymize(uid) for uid in user_ids] if user_ids is not None else None
        audience: ExposedAudience | None = None
        after_exposure: list[dict[str, Any]] = []
        if ab_test is not None:
            audience = await self._ab_tests.get_exposed_audience(ab_test, set(anon_ids) if anon_ids is not None else None)
            audience.require_user_based(ab_test.ab_test_key)
            if not audience.anonymized_user_ids:
                return self._empty_response()
            anon_ids = list(audience.anonymized_user_ids)
            after_exposure = audience.pipeline_stages

        # filtered by an A/B test arm, the share is of the users exposed to it
        if audience is not None:
            total_students = len(audience.anonymized_user_ids)
        else:
            total_students = await self._count_registered_students(user_ids)
        started_count = await self._count_started_users(user_ids, start_date, end_date, audience)

        engagement_match = self._engagement_match(start_date, end_date, anon_ids)

        returned_count = await self._count_returned_users(engagement_match, after_exposure)
        priority_users = await self._count_users_by_priority(engagement_match, after_exposure, is_priority=True)
        non_priority_users = await self._count_users_by_priority(engagement_match, after_exposure, is_priority=False)
        top_sectors = await self._sector_stats(engagement_match, after_exposure)

        return {
            "total_registered_students": total_students,
            "started": {
                "count": started_count,
                "percentage": round(started_count / total_students * 100, 1) if total_students > 0 else 0.0,
            },
            # A share of those who started, not of everyone registered.
            "returned_2_plus": {
                "count": returned_count,
                "percentage": round(returned_count / started_count * 100, 1) if started_count > 0 else 0.0,
            },
            "priority_sector_users": priority_users,
            "non_priority_sector_users": non_priority_users,
            "top_sectors": top_sectors,
        }


async def get_career_explorer_module_repository(
    application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
    userdata_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_userdata_db),
    metrics_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_metrics_db),
    career_explorer_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_career_explorer_db),
) -> CareerExplorerModuleRepository:
    return CareerExplorerModuleRepository(application_db, userdata_db, metrics_db, career_explorer_db)


class JobsModuleAnalyticsRepository:
    """
    The per-jobseeker half of the Jobs module summary, aggregated from metric_events.

    jobs_sourced comes from the matching service and is handled by the route; everything here
    is about what jobseekers did: JOB_MATCHES_GENERATED (one document per matched profile) and
    JOB_VIEWED (one document per user/listing pair).

    Filtered by an A/B test arm, it counts only the users exposed to the arm, and only their documents updated from
    their first exposure on: both keep a user's latest matching, or view of the listing. The Jobs module has no
    conversation session, so only user-based A/B tests apply.
    """

    def __init__(
        self,
        application_db: AsyncIOMotorDatabase,
        userdata_db: AsyncIOMotorDatabase,
        metrics_db: AsyncIOMotorDatabase,
    ):
        self._prefs = application_db.get_collection(Collections.USER_PREFERENCES)
        self._plain_data = userdata_db.get_collection(Collections.PLAIN_PERSONAL_DATA)
        self._metrics = metrics_db.get_collection(Collections.COMPASS_METRICS)
        self._ab_tests = ABTestExposureRepository(userdata_db, metrics_db)

    async def _resolve_user_ids(self, institution_names: Optional[list[str]]) -> Optional[set[str]]:
        """The user_ids in scope, or None for "every institution" — the contract the other repos here use."""
        if not institution_names:
            return None
        docs = await self._plain_data.find(
            {f"data.{PLAIN_DATA_SCHOOL_KEY}": {"$in": institution_names}}, {"user_id": 1}
        ).to_list(length=None)
        return {d["user_id"] for d in docs if d.get("user_id")}

    async def _count_registered_users(self, user_ids: Optional[set[str]]) -> int:
        if user_ids is not None:
            return len(user_ids)
        return await self._prefs.count_documents({})

    @staticmethod
    def _event_match(event_type: EventType, anon_ids: Optional[list[str]]) -> dict:
        match: dict = {"event_type": {"$eq": event_type.value}}
        if anon_ids is not None:
            match["anonymized_user_id"] = {"$in": anon_ids}
        return match

    async def _count_distinct_users(self, match: dict, after_exposure: list[dict[str, Any]]) -> int:
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$group": {"_id": "$anonymized_user_id"}},
            {"$count": "total"},
        ]
        result = await self._metrics.aggregate(pipeline).to_list(length=1)
        return result[0]["total"] if result else 0

    async def _jobs_viewed_per_user(self, match: dict, after_exposure: list[dict[str, Any]]) -> float:
        """Distinct listings opened, averaged over the jobseekers who opened at least one."""
        pipeline = [
            {"$match": match},
            *after_exposure,
            {"$group": {"_id": "$anonymized_user_id", "jobs": {"$addToSet": "$job_id"}}},
            {"$group": {"_id": None, "viewers": {"$sum": 1}, "jobs_viewed": {"$sum": {"$size": "$jobs"}}}},
        ]
        result = await self._metrics.aggregate(pipeline).to_list(length=1)
        if not result or not result[0]["viewers"]:
            return 0.0
        return round(result[0]["jobs_viewed"] / result[0]["viewers"], 1)

    async def get_jobs_engagement(self, institution_names: Optional[list[str]] = None,
                                  ab_test: ABTestArmFilter | None = None) -> dict:
        """
        profiles_with_matches, its share of registered users (of the users exposed to the arm, if filtered by an A/B
        test arm), and jobs viewed per viewer.

        :raises SessionBasedABTestNotSupportedError: if ab_test is a session-based A/B test
        """
        empty = {
            "profiles_with_matches": 0,
            "profiles_with_matches_percentage": 0.0,
            "jobs_viewed_per_user": 0.0,
        }
        user_ids = await self._resolve_user_ids(institution_names)
        # An institution filter matching nobody is a real, empty answer — not "everyone".
        if user_ids is not None and not user_ids:
            return empty

        anon_ids = [_anonymize(uid) for uid in user_ids] if user_ids is not None else None
        after_exposure: list[dict[str, Any]] = []
        if ab_test is None:
            total_users = await self._count_registered_users(user_ids)
        else:
            audience = await self._ab_tests.get_exposed_audience(ab_test, set(anon_ids) if anon_ids is not None else None)
            audience.require_user_based(ab_test.ab_test_key)
            if not audience.anonymized_user_ids:
                return empty
            anon_ids = list(audience.anonymized_user_ids)
            after_exposure = audience.pipeline_stages
            total_users = len(audience.anonymized_user_ids)

        matched_profiles = await self._count_distinct_users(
            self._event_match(EventType.JOB_MATCHES_GENERATED, anon_ids), after_exposure
        )
        jobs_viewed_per_user = await self._jobs_viewed_per_user(
            self._event_match(EventType.JOB_VIEWED, anon_ids), after_exposure
        )

        return {
            "profiles_with_matches": matched_profiles,
            "profiles_with_matches_percentage": (
                round(matched_profiles / total_users * 100, 1) if total_users > 0 else 0.0
            ),
            "jobs_viewed_per_user": jobs_viewed_per_user,
        }


async def get_jobs_module_analytics_repository(
    application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
    userdata_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_userdata_db),
    metrics_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_metrics_db),
) -> JobsModuleAnalyticsRepository:
    return JobsModuleAnalyticsRepository(application_db, userdata_db, metrics_db)
