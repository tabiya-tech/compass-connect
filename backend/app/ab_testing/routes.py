"""
The A/B testing API. The frontend uses it to know which arm of each A/B test a user (or session) gets, so it renders
the same arm the backend uses.
"""

import logging
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from app.ab_testing.service import get_ab_testing_service
from app.ab_testing.types import ABTestAttributes, ABTestKey, ArmKey
from app.constants.errors import HTTPErrorResponse
from app.context_vars import session_id_ctx_var, user_id_ctx_var
from app.errors.constants import NO_PERMISSION_FOR_SESSION
from app.users.auth import Authentication, UserInfo
from app.users.get_user_preferences_repository import get_user_preferences_repository
from app.users.repositories import IUserPreferenceRepository

logger = logging.getLogger(__name__)


class AssignmentResponse(BaseModel):
    """The arm a user gets in one A/B test."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    arm: ArmKey

    in_ab_test: bool
    """False when the user got the default arm without taking part."""


def add_ab_testing_routes(app: FastAPI, auth: Authentication) -> None:
    """Adds `GET /ab-tests/assignments`. It is always there: with no A/B tests configured, it returns none."""
    router = APIRouter(prefix="/ab-tests", tags=["ab-tests"])

    @router.get(
        path="/assignments",
        responses={HTTPStatus.FORBIDDEN: {"model": HTTPErrorResponse},
                   HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse}},
        description="The user's arm in every configured A/B test, by A/B test key. Empty when there are no A/B "
                    "tests.")
    async def _get_assignments(
            session_id: Annotated[int | None, Query(
                description="The user's current session. Without it, the user gets the default arm of session-based "
                            "A/B tests.")] = None,
            user_preferences_repository: IUserPreferenceRepository = Depends(get_user_preferences_repository),
            user_info: UserInfo = Depends(auth.get_user_info())) -> dict[ABTestKey, AssignmentResponse]:
        user_id_ctx_var.set(user_info.user_id)
        if session_id is not None:
            # int, like every other route sets it; mypy infers str from the variable's default
            session_id_ctx_var.set(session_id)  # type: ignore[arg-type]

        try:
            preferences = await user_preferences_repository.get_user_preference_by_user_id(user_info.user_id)
        except Exception as e:
            logger.exception(e)
            raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                                detail="Oops! Something went wrong.") from e

        if session_id is not None and (preferences is None or session_id not in (preferences.sessions or [])):
            logger.warning("Unauthorized access to session_id: %s by user_id: %s", session_id, user_info.user_id)
            raise HTTPException(status_code=HTTPStatus.FORBIDDEN, detail=NO_PERMISSION_FOR_SESSION)

        assignments = await get_ab_testing_service().get_assignments(ABTestAttributes(
            user_id=user_info.user_id,
            session_id=session_id,
            signed_up_at=preferences.accepted_tc if preferences else None))
        return {key: AssignmentResponse(arm=assignment.arm, in_ab_test=assignment.in_ab_test)
                for key, assignment in assignments.items()}

    app.include_router(router)
