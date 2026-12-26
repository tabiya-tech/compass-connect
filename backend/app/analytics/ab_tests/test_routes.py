import base64
from http import HTTPStatus
from typing import Generator
from unittest.mock import AsyncMock

import pytest
from fastapi import APIRouter, FastAPI
from starlette.testclient import TestClient

from app.analytics.ab_tests.repository import ABTestExposureRepository, get_ab_test_exposure_repository
from app.analytics.ab_tests.routes import add_ab_tests_analytics_routes
from app.analytics.ab_tests.types import ABTestArmExposures, ABTestExposures

TestClientWithMocks = tuple[TestClient, AsyncMock]

_API_KEY_HEADER = {"x-api-key": "some-key"}

_GIVEN_AB_TESTS = [ABTestExposures(ab_test_key="welcome_message", bucket_version=1, unit="user", arms=[
    ABTestArmExposures(arm="CONTROL", exposed_users=10),
    ABTestArmExposures(arm="FRIENDLY", exposed_users=12),
])]


def _encode_institution_id(name: str) -> str:
    return base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


@pytest.fixture(scope="function")
def client_with_mocks() -> Generator[TestClientWithMocks, None, None]:
    mocked_repository = AsyncMock(spec=ABTestExposureRepository)
    mocked_repository.get_ab_tests.return_value = _GIVEN_AB_TESTS

    app = FastAPI()
    app.dependency_overrides[get_ab_test_exposure_repository] = lambda: mocked_repository
    router = APIRouter(prefix="/analytics")
    add_ab_tests_analytics_routes(router)
    app.include_router(router)

    yield TestClient(app, raise_server_exceptions=False), mocked_repository


class TestGetABTests:
    def test_returns_the_ab_tests_with_their_exposed_users(self, client_with_mocks: TestClientWithMocks):
        # GIVEN A/B tests users were exposed to
        client, mocked_repository = client_with_mocks

        # WHEN they are requested
        actual_response = client.get("/analytics/ab-tests", headers=_API_KEY_HEADER)

        # THEN they are returned, with the users exposed to each arm
        assert actual_response.status_code == HTTPStatus.OK
        assert actual_response.json() == {"ab_tests": [ab_test.model_dump() for ab_test in _GIVEN_AB_TESTS]}
        # AND everyone was counted
        mocked_repository.get_ab_tests.assert_awaited_once_with(None)

    def test_counts_only_the_users_of_the_given_institutions(self, client_with_mocks: TestClientWithMocks):
        # GIVEN the users of two institutions
        client, mocked_repository = client_with_mocks
        given_users = {"anonymized-1", "anonymized-2"}
        mocked_repository.get_anonymized_users_of_institutions.return_value = given_users

        # WHEN the A/B tests are requested for those institutions
        institution_ids = ",".join(_encode_institution_id(name) for name in ("School A", "School B"))
        actual_response = client.get(f"/analytics/ab-tests?institution_ids={institution_ids}", headers=_API_KEY_HEADER)

        # THEN only their users are counted
        assert actual_response.status_code == HTTPStatus.OK
        mocked_repository.get_anonymized_users_of_institutions.assert_awaited_once_with(["School A", "School B"])
        mocked_repository.get_ab_tests.assert_awaited_once_with(given_users)

    def test_returns_400_for_an_institution_id_that_is_not_base64url(self, client_with_mocks: TestClientWithMocks):
        # GIVEN an institution id that cannot be decoded
        client, mocked_repository = client_with_mocks
        given_institution_ids = "a"

        # WHEN the A/B tests are requested for it
        actual_response = client.get(f"/analytics/ab-tests?institution_ids={given_institution_ids}", headers=_API_KEY_HEADER)

        # THEN expect a bad request, and nothing read
        assert actual_response.status_code == HTTPStatus.BAD_REQUEST
        mocked_repository.get_ab_tests.assert_not_awaited()

    def test_returns_403_without_an_api_key(self, client_with_mocks: TestClientWithMocks):
        # GIVEN a caller without an api key
        client, _ = client_with_mocks

        # WHEN the A/B tests are requested
        actual_response = client.get("/analytics/ab-tests")

        # THEN they are refused
        assert actual_response.status_code == HTTPStatus.FORBIDDEN

    def test_returns_500_when_the_repository_raises(self, client_with_mocks: TestClientWithMocks):
        # GIVEN the exposures cannot be read
        client, mocked_repository = client_with_mocks
        mocked_repository.get_ab_tests.side_effect = Exception("db down")

        # WHEN the A/B tests are requested
        actual_response = client.get("/analytics/ab-tests", headers=_API_KEY_HEADER)

        # THEN expect an internal server error
        assert actual_response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
