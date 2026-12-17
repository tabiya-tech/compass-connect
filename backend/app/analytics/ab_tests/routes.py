import logging
from http import HTTPStatus
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from app.analytics.ab_tests.repository import ABTestExposureRepository, get_ab_test_exposure_repository
from app.analytics.ab_tests.types import ABTestArmFilter, ABTestsResponse
from app.constants.errors import HTTPErrorResponse
from app.users.access_role import decode_institution_id
from app.users.auth import ApiKeyAuth

logger = logging.getLogger(__name__)

_api_key_auth = ApiKeyAuth()


def get_ab_test_arm_filter(
        ab_test_key: Optional[str] = Query(
            default=None, description="Limit the results to the users exposed to an arm of this A/B test. Needs `arm`"),
        arm: Optional[str] = Query(
            default=None, description="The arm of `ab_test_key`. Results are counted from each user's first exposure"),
) -> Optional[ABTestArmFilter]:
    """The A/B test arm filter of an analytics endpoint: both query parameters, or neither."""
    if ab_test_key is None and arm is None:
        return None
    # an empty value is refused too, rather than read as no filter: the caller asked for an arm
    if not ab_test_key or not arm:
        raise HTTPException(status_code=HTTPStatus.BAD_REQUEST,
                            detail="ab_test_key and arm must be given together, and not be empty")
    return ABTestArmFilter(ab_test_key=ab_test_key, arm=arm)


def add_ab_tests_analytics_routes(router: APIRouter) -> None:
    """Adds `GET /ab-tests`, server-to-server (api-key auth) like the other compass-analytics endpoints."""
    @router.get(
        "/ab-tests",
        response_model=ABTestsResponse,
        dependencies=[Depends(_api_key_auth)],
        responses={
            HTTPStatus.BAD_REQUEST: {"model": HTTPErrorResponse},
            HTTPStatus.UNAUTHORIZED: {"model": HTTPErrorResponse},
            HTTPStatus.INTERNAL_SERVER_ERROR: {"model": HTTPErrorResponse},
        },
        description="The A/B tests users were exposed to, with the users exposed to each arm, in the given scope. "
                    "Filter the other analytics by an arm with their `ab_test_key` and `arm` parameters.",
    )
    async def get_ab_tests(
            institution_ids: Optional[str] = Query(
                default=None, description="Comma-separated, base64url-encoded institution ids to scope to"),
            repository: ABTestExposureRepository = Depends(get_ab_test_exposure_repository),
    ) -> ABTestsResponse:
        institution_names = None
        if institution_ids:
            try:
                institution_names = [decode_institution_id(encoded) for encoded in institution_ids.split(",") if encoded]
            except ValueError as exc:  # binascii.Error and UnicodeDecodeError are both ValueErrors
                raise HTTPException(status_code=HTTPStatus.BAD_REQUEST,
                                    detail="institution_ids must be base64url-encoded institution ids") from exc

        try:
            anonymized_user_ids = None
            if institution_names is not None:
                anonymized_user_ids = await repository.get_anonymized_users_of_institutions(institution_names)
            return ABTestsResponse(ab_tests=await repository.get_ab_tests(anonymized_user_ids))
        except Exception as exc:
            logger.exception(exc)
            raise HTTPException(status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
                                detail="Unexpected error fetching the A/B tests") from exc
