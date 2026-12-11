"""
The experiments API, served under `/features/<feature id>`, i.e. `/features/experiments` with the feature id from
README.md. The frontend uses it to know which variant of each experiment a user (or session) gets.
"""

import logging
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from app.constants.errors import HTTPErrorResponse
from app.context_vars import session_id_ctx_var, user_id_ctx_var
from app.errors.constants import NO_PERMISSION_FOR_SESSION
from app.users.auth import Authentication, UserInfo
from app.users.get_user_preferences_repository import get_user_preferences_repository
from app.users.repositories import IUserPreferenceRepository
from features.experiments.service import get_experiment_service
from features.experiments.types import ExperimentAttributes, ExperimentKey, VariantKey

logger = logging.getLogger(__name__)


class AssignmentResponse(BaseModel):
    """The variant a user gets in one experiment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    variant: VariantKey

    in_experiment: bool
    """False when the user got the default variant without taking part."""


def get_experiments_router(auth: Authentication) -> APIRouter:
    """:return: the experiments API. The feature loader serves it under `/features/<feature id>`."""
    router = APIRouter(tags=["experiments"])

    @router.get(
        path="/assignments",
        responses={HTTPStatus.FORBIDDEN: {"model": HTTPErrorResponse},
                   HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse}},
        description="The user's variant in every configured experiment, by experiment key. Empty when there are "
                    "no experiments.")
    async def _get_assignments(
            session_id: Annotated[int | None, Query(
                description="The user's current session. Without it, the user gets the default variant of "
                            "session-based experiments.")] = None,
            user_preferences_repository: IUserPreferenceRepository = Depends(get_user_preferences_repository),
            user_info: UserInfo = Depends(auth.get_user_info())) -> dict[ExperimentKey, AssignmentResponse]:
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

        assignments = await get_experiment_service().get_assignments(ExperimentAttributes(
            user_id=user_info.user_id,
            session_id=session_id,
            signed_up_at=preferences.accepted_tc if preferences else None))
        return {key: AssignmentResponse(variant=assignment.variant, in_experiment=assignment.in_experiment)
                for key, assignment in assignments.items()}

    return router
