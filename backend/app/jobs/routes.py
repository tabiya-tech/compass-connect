from __future__ import annotations

import asyncio
import logging
from http import HTTPStatus
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Response
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.matching.client import MatchingServiceError
from app.matching.get_service import get_matching_service
from app.analytics.types import PaginatedListResponse
from app.constants.errors import HTTPErrorResponse
from app.job_preferences.get_job_preferences_service import get_job_preferences_service
from app.job_preferences.service import IJobPreferencesService
from app.jobs.get_job_service import get_job_service
from app.jobs.user_matches import find_matches_for_user
from app.jobs.service import (
    IJobService,
    JobDocument,
    JobStats,
    MatchedJobsResponse,
)
from app.metrics.services.get_metrics_service import get_metrics_service
from app.metrics.services.service import IMetricsService
from app.metrics.types import JobMatchesGeneratedEvent
from app.programme_skills.repository import ProgrammeSkillsRepository
from app.server_dependencies.database_collections import Collections
from app.server_dependencies.db_dependencies import CompassDBProvider
from app.user_profile.repository import UserProfileRepository
from app.users.auth import Authentication, UserInfo

logger = logging.getLogger(__name__)


# ─── Module-level lazy singletons ────────────────────────────────────────────

_user_profile_repo_lock = asyncio.Lock()
_user_profile_repo_singleton: Optional[UserProfileRepository] = None


async def _get_user_profile_repository(
    application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
    userdata_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_userdata_db),
) -> UserProfileRepository:
    global _user_profile_repo_singleton
    if _user_profile_repo_singleton is None:
        async with _user_profile_repo_lock:
            if _user_profile_repo_singleton is None:
                _user_profile_repo_singleton = UserProfileRepository(application_db, userdata_db)
    return _user_profile_repo_singleton


_programme_skills_repo_lock = asyncio.Lock()
_programme_skills_repo_singleton: Optional[ProgrammeSkillsRepository] = None


async def _get_programme_skills_repository(
    application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
) -> ProgrammeSkillsRepository:
    global _programme_skills_repo_singleton
    if _programme_skills_repo_singleton is None:
        async with _programme_skills_repo_lock:
            if _programme_skills_repo_singleton is None:
                _programme_skills_repo_singleton = ProgrammeSkillsRepository(
                    application_db.get_collection(Collections.PROGRAMME_SKILLS)
                )
    return _programme_skills_repo_singleton


def add_jobs_routes(app: FastAPI, authentication: Optional[Authentication] = None):
    """
    Add all routes related to jobs to the FastAPI app.
    :param app: FastAPI: The FastAPI app to add the routes to.
    :param authentication: Optional[Authentication]: when provided, enables the authenticated
        /jobs/matched route which returns personalised matches via the matching service.
    """
    router = APIRouter(prefix="/jobs", tags=["jobs"])

    @router.get(
        "/stats",
        response_model=JobStats,
        responses={HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse}},
        description="Get aggregate stats for jobs: total count, distinct sectors, distinct source platforms.",
    )
    async def get_job_stats(
        response: Response,
        job_service: IJobService = Depends(get_job_service),
    ):
        response.headers["Access-Control-Allow-Origin"] = "*"
        try:
            return await job_service.get_job_stats()
        except Exception as exc:
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                detail="Failed to fetch job stats",
            ) from exc

    @router.get(
        "",
        response_model=PaginatedListResponse[JobDocument],
        responses={
            HTTPStatus.BAD_REQUEST: {"model": HTTPErrorResponse},
            HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse},
        },
        description="List jobs with optional filters and cursor-based pagination.",
    )
    async def list_jobs(
        response: Response,
        search: Optional[str] = Query(default=None, description="Search by job title"),
        category: Optional[list[str]] = Query(
            default=None,
            description="Filter by job category; repeat to match any of several (e.g. ?category=Health&category=IT)",
        ),
        employment_type: Optional[list[str]] = Query(
            default=None,
            description="Filter by employment type; repeat to match any of several (e.g. ?employment_type=full_time&employment_type=contract)",
        ),
        location: Optional[list[str]] = Query(
            default=None,
            description="Filter by job location; repeat to match any of several (e.g. ?location=Lusaka&location=Ndola)",
        ),
        skills: Optional[str] = Query(default=None, description="Filter by skill label (case-insensitive substring)"),
        days: Optional[int] = Query(default=None, ge=1, le=3650, description="Only include jobs posted within the last N days"),
        cursor: Optional[str] = Query(default=None, description="Pagination cursor (next_cursor) from the previous response"),
        limit: Annotated[int, Query(ge=1, le=100, description="Max items per page")] = 20,
        include: Optional[str] = Query(default=None, description="Comma-separated: 'count' to include total"),
        job_service: IJobService = Depends(get_job_service),
    ):
        """
        List jobs from the matching service.

        Optional query parameters filter by title, category, employment type, location,
        skill, and/or posted_date window. Pagination is cursor-based: pass the
        `meta.next_cursor` from the previous response as `cursor` to fetch the next page
        (results are ordered newest-first). Pass `include=count` to receive the filtered
        total in `meta.total`.
        """
        response.headers["Access-Control-Allow-Origin"] = "*"
        try:
            return await job_service.list_jobs(
                search=search,
                category=category,
                employment_type=employment_type,
                location=location,
                skills=skills,
                days=days,
                cursor=cursor,
                limit=limit,
                include=include,
            )
        except HTTPException:
            raise
        except MatchingServiceError as exc:
            logger.error("Matching service error while listing jobs: %s", exc)
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                detail="Matching service unavailable",
            ) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                detail="Failed to fetch jobs",
            ) from exc

    if authentication is not None:
        @router.get(
            "/matched",
            response_model=MatchedJobsResponse,
            responses={
                HTTPStatus.UNAUTHORIZED: {"model": HTTPErrorResponse},
                HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse},
            },
            description=(
                "Return jobs personalised for the authenticated user. Prefers live S&I-extracted "
                "skills; falls back to the user's programme catalog skills; returns an empty list "
                "with skills_source=none when neither is available so the frontend can render an "
                "explanatory empty state instead of generic fallback matches."
            ),
        )
        async def get_matched_jobs(
            user_info: UserInfo = Depends(authentication.get_user_info()),
            job_preferences_service: IJobPreferencesService = Depends(get_job_preferences_service),
            user_profile_repo: UserProfileRepository = Depends(_get_user_profile_repository),
            programme_skills_repo: ProgrammeSkillsRepository = Depends(_get_programme_skills_repository),
            metrics_service: IMetricsService = Depends(get_metrics_service),
            limit: Annotated[int, Query(ge=1, le=100, description="Max results")] = 20,
        ):
            try:
                matched = await find_matches_for_user(
                    user_id=user_info.user_id,
                    limit=limit,
                    user_profile_repo=user_profile_repo,
                    programme_skills_repo=programme_skills_repo,
                    job_preferences_service=job_preferences_service,
                    matching_service=get_matching_service(),
                )
                results = matched.matches

                # Only a run that actually produced matches marks the profile as matched — this is
                # what `profiles_with_matches` counts. Recording is fire-and-forget: the service
                # swallows its own failures, and building the event is guarded here so a metrics
                # problem can never turn a good set of matches into a 500.
                if results:
                    try:
                        await metrics_service.record_event(
                            JobMatchesGeneratedEvent(user_id=user_info.user_id, matches_count=len(results))
                        )
                    except Exception:  # pylint: disable=broad-except
                        logger.exception("Failed to record the job matches generated event for user %s", user_info.user_id)

                return matched

            except HTTPException:
                raise
            except MatchingServiceError as exc:
                logger.error("Matching service error for user %s: %s", user_info.user_id, exc)
                raise HTTPException(
                    status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                    detail="Matching service unavailable",
                ) from exc
            except Exception as exc:
                logger.exception("Error in get_matched_jobs for user %s", user_info.user_id)
                raise HTTPException(
                    status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                    detail="Failed to fetch matched jobs",
                ) from exc

    app.include_router(router)
