from datetime import datetime, timezone
from http import HTTPStatus
from typing import Any, Generator
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.app_config import ApplicationConfig, set_application_config
from app.errors.handlers import register_exception_handlers
from app.integration import routes as integration_routes_module
from app.integration.return_url_validation import InvalidReturnUrlError
from app.integration.routes import add_integration_routes, get_integration_service
from app.integration.service import IntegrationService, ExternalUserConflictError, InvalidHandoffLinkError, \
    ExternalUserNotFoundError, ExternalUserResultsResponse, ConversationResults, InvalidWebhookError
from app.job_preferences.get_job_preferences_service import get_job_preferences_service
from app.jobs import routes as jobs_routes_module
from app.jobs.service import MatchedJobDocument, MatchedJobsResponse
from app.matching.client import MatchingServiceError
from app.integration.types import CreateExternalUserResponse, ExternalUserResponse, HandoffLinkResponse, \
    HandoffAction, ExternalUserConflict, HandoffExchangeResponse

_API_KEY = "test-api-key"
_WEBHOOK_SECRET = "s" * 43  # nosec B105 # test fixture, not a credential
_CREATED_AT = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)


def _response() -> CreateExternalUserResponse:
    return CreateExternalUserResponse(
        result="User created, hand-off link issued.",
        user=ExternalUserResponse(external_id="ext-1", email="person@example.com", created_at=_CREATED_AT),
        link=HandoffLinkResponse(url="https://compass.example.org/#/handoff?token=abc", expires_at=_CREATED_AT))


@pytest.fixture(scope="function")
def mocked_service() -> AsyncMock:
    return AsyncMock(spec=IntegrationService)


def _build_client(config: ApplicationConfig, mocked_service: AsyncMock) -> TestClient:
    set_application_config(config)
    app = FastAPI()
    register_exception_handlers(app)
    app.dependency_overrides[get_integration_service] = lambda: mocked_service
    add_integration_routes(app)
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="function")
def direct_ingress(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("INGRESS_MODE", "direct")
    monkeypatch.setenv("TARGET_ENVIRONMENT_TYPE", "prod")
    monkeypatch.setenv("FIREBASE_PROJECT_ID", "test-project")


@pytest.fixture(scope="function")
def client(setup_application_config: ApplicationConfig, mocked_service: AsyncMock, direct_ingress,
           monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient, Any, None]:
    monkeypatch.setenv("API_KEYS", _API_KEY)
    yield _build_client(setup_application_config, mocked_service)


def _post_user(client: TestClient, body: dict, api_key: str | None = _API_KEY):
    headers = {"x-api-key": api_key} if api_key is not None else {}
    return client.post("/integration/users", json=body, headers=headers)


class TestCreateUserRoute:
    @pytest.mark.parametrize("given_created, expected_status", [
        (True, HTTPStatus.CREATED),
        (False, HTTPStatus.OK),
    ])
    def test_status_tells_whether_the_user_was_created(self, client: TestClient, mocked_service: AsyncMock,
                                                       given_created: bool, expected_status: HTTPStatus):
        # GIVEN the service creates the user, or finds it
        mocked_service.create_user.return_value = (given_created, _response())

        # WHEN the platform posts a user
        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com"})

        # THEN the status says which one, and the body has the user and the link
        assert actual.status_code == expected_status
        assert actual.json()["user"]["external_id"] == "ext-1"
        assert actual.json()["link"]["url"] == "https://compass.example.org/#/handoff?token=abc"

    def test_external_id_allows_letters_digits_and_separators(self, client: TestClient,
                                                              mocked_service: AsyncMock):
        mocked_service.create_user.return_value = (True, _response())

        actual = _post_user(client, {"external_id": "PRM.000_123:a@b-c", "email": "person@example.com"})

        assert actual.status_code == HTTPStatus.CREATED

    def test_return_url_not_allowed_is_422(self, client: TestClient, mocked_service: AsyncMock):
        mocked_service.create_user.side_effect = InvalidReturnUrlError("return_url is not allowed on this instance.")

        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com",
                                     "return_url": "https://other.example.org/"})

        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert actual.json()["detail"] == "return_url is not allowed on this instance."

    def test_return_url_longer_than_2048_is_422(self, client: TestClient, mocked_service: AsyncMock):
        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com",
                                     "return_url": "https://partner.example.org/" + "x" * 2048})

        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mocked_service.create_user.assert_not_called()

    def test_webhook_not_allowed_is_422(self, client: TestClient, mocked_service: AsyncMock):
        mocked_service.create_user.side_effect = InvalidWebhookError("webhooks are not enabled on this instance.")

        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com",
                                     "webhook_url": "https://api.partner.example.org/hook",
                                     "webhook_secret": _WEBHOOK_SECRET})

        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert actual.json()["detail"] == "webhooks are not enabled on this instance."

    def test_webhook_secret_is_not_in_the_response(self, client: TestClient, mocked_service: AsyncMock):
        # GIVEN the service stores the webhook
        given = _response()
        given.user.webhook_url = "https://api.partner.example.org/hook"
        mocked_service.create_user.return_value = (True, given)

        # WHEN the platform sends a webhook URL and secret
        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com",
                                     "webhook_url": "https://api.partner.example.org/hook",
                                     "webhook_secret": _WEBHOOK_SECRET})

        # THEN the service gets the secret, and the response has the URL but not the secret
        assert mocked_service.create_user.await_args.args[0].webhook_secret.get_secret_value() == _WEBHOOK_SECRET
        assert actual.json()["user"]["webhook_url"] == "https://api.partner.example.org/hook"
        assert _WEBHOOK_SECRET not in actual.text

    def test_request_is_normalised_and_defaults_to_build_profile(self, client: TestClient,
                                                                  mocked_service: AsyncMock):
        # GIVEN the service creates the user
        mocked_service.create_user.return_value = (True, _response())

        # WHEN the platform posts an email with capitals and spaces, without an action
        _post_user(client, {"external_id": " ext-1 ", "email": " Person@Example.COM "})

        # THEN the service gets the trimmed external id, the lowercase email and the default action
        actual_request = mocked_service.create_user.await_args.args[0]
        assert actual_request.external_id == "ext-1"
        assert actual_request.email == "person@example.com"
        assert actual_request.action == HandoffAction.BUILD_PROFILE

    @pytest.mark.parametrize("given_conflict", list(ExternalUserConflict))
    def test_conflicts_are_409_with_an_error_code(self, client: TestClient, mocked_service: AsyncMock,
                                                  given_conflict: ExternalUserConflict):
        # GIVEN the service refuses the user
        mocked_service.create_user.side_effect = ExternalUserConflictError(given_conflict)

        # WHEN the platform posts it
        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com"})

        # THEN the response is a 409 with the reason as error code and a description
        assert actual.status_code == HTTPStatus.CONFLICT
        assert actual.json()["error_code"] == given_conflict.value
        assert actual.json()["detail"]

    @pytest.mark.parametrize("given_body", [
        pytest.param({"email": "person@example.com"}, id="missing external_id"),
        pytest.param({"external_id": "ext-1"}, id="missing email"),
        pytest.param({"external_id": "", "email": "person@example.com"}, id="empty external_id"),
        pytest.param({"external_id": "x" * 129, "email": "person@example.com"}, id="external_id too long"),
        pytest.param({"external_id": "org/ext-1", "email": "person@example.com"}, id="external_id with a slash"),
        pytest.param({"external_id": "Ana Pérez", "email": "person@example.com"}, id="external_id with free text"),
        pytest.param({"external_id": ".", "email": "person@example.com"}, id="external_id is a dot segment"),
        pytest.param({"external_id": "..", "email": "person@example.com"}, id="external_id is a double-dot segment"),
        pytest.param({"external_id": "ext-1", "email": "not-an-email"}, id="invalid email"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com", "action": "delete_user"},
                     id="unknown action"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com", "gender": "F"},
                     id="unknown field (no personal data beyond the email)"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/hook"}, id="webhook_url without a secret"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com", "webhook_secret": _WEBHOOK_SECRET},
                     id="webhook_secret without a url"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/hook", "webhook_secret": "s" * 42},
                     id="webhook_secret too short"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/hook", "webhook_secret": "s" * 42 + "="},
                     id="webhook_secret with padding or not base64url"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/" + "x" * 2048,
                      "webhook_secret": _WEBHOOK_SECRET}, id="webhook_url longer than 2048"),
    ])
    def test_invalid_body_is_422(self, client: TestClient, mocked_service: AsyncMock, given_body: dict):
        actual = _post_user(client, given_body)
        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mocked_service.create_user.assert_not_called()

    @pytest.mark.parametrize("given_body", [
        pytest.param({"external_id": "ext-1", "email": "person@example.com", "webhook_secret": _WEBHOOK_SECRET},
                     id="webhook_secret without a url (an error of the whole body)"),
        pytest.param({"external_id": "ext-1", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/hook", "webhook_secret": "t" * 42},
                     id="webhook_secret too short (an error of the field)"),
        pytest.param({"external_id": "", "email": "person@example.com",
                      "webhook_url": "https://api.partner.example.org/hook", "webhook_secret": _WEBHOOK_SECRET},
                     id="valid webhook_secret, another field invalid"),
    ])
    def test_webhook_secret_is_not_in_a_422(self, client: TestClient, given_body: dict):
        # WHEN a body with a webhook secret is rejected
        actual = _post_user(client, given_body)

        # THEN the errors are returned, without the secret
        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        assert actual.json()["detail"]
        assert given_body["webhook_secret"] not in actual.text

    @pytest.mark.parametrize("given_api_key", [None, "wrong-key"])
    def test_missing_or_wrong_api_key_is_rejected(self, client: TestClient, mocked_service: AsyncMock,
                                                  given_api_key: str | None):
        actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com"}, given_api_key)
        assert actual.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN)
        mocked_service.create_user.assert_not_called()


def test_without_api_keys_every_call_is_forbidden(setup_application_config: ApplicationConfig,
                                                  mocked_service: AsyncMock, direct_ingress,
                                                  monkeypatch: pytest.MonkeyPatch):
    # GIVEN an instance without API_KEYS (the integration API is off, like the other API key routes)
    monkeypatch.setenv("API_KEYS", "")
    client = _build_client(setup_application_config, mocked_service)

    # WHEN a platform posts a user with some key
    actual = _post_user(client, {"external_id": "ext-1", "email": "person@example.com"}, "any-key")

    # THEN it is forbidden
    assert actual.status_code == HTTPStatus.FORBIDDEN
    mocked_service.create_user.assert_not_called()


def _get_results(client: TestClient, external_id: str, api_key: str | None = _API_KEY):
    headers = {"x-api-key": api_key} if api_key is not None else {}
    return client.get(f"/integration/users/{external_id}/results", headers=headers)


class TestResultsRoute:
    def test_results(self, client: TestClient, mocked_service: AsyncMock):
        # GIVEN the service finds the user
        mocked_service.get_results.return_value = ExternalUserResultsResponse(
            external_id="ext-1", email="person@example.com",
            conversations=[ConversationResults(session_id=1, conversation_completed=True,
                                               conversation_conducted_at=_CREATED_AT, experiences=[])])

        # WHEN the platform fetches the results
        actual = _get_results(client, "ext-1")

        # THEN it gets them
        assert actual.status_code == HTTPStatus.OK
        assert actual.json()["conversations"][0]["conversation_completed"] is True
        mocked_service.get_results.assert_awaited_once_with("ext-1")

    def test_unknown_user_is_404(self, client: TestClient, mocked_service: AsyncMock):
        mocked_service.get_results.side_effect = ExternalUserNotFoundError()

        actual = _get_results(client, "ext-1")

        assert actual.status_code == HTTPStatus.NOT_FOUND
        assert actual.json()["detail"]

    @pytest.mark.parametrize("given_external_id", ["Ana%20P%C3%A9rez", "x" * 129])
    def test_external_id_outside_the_pattern_is_422(self, client: TestClient, mocked_service: AsyncMock,
                                                    given_external_id: str):
        actual = _get_results(client, given_external_id)

        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mocked_service.get_results.assert_not_called()

    @pytest.mark.parametrize("given_api_key", [None, "wrong-key"])
    def test_missing_or_wrong_api_key_is_rejected(self, client: TestClient, mocked_service: AsyncMock,
                                                  given_api_key: str | None):
        actual = _get_results(client, "ext-1", given_api_key)

        assert actual.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN)
        mocked_service.get_results.assert_not_called()


def _get_job_matches(client: TestClient, external_id: str, api_key: str | None = _API_KEY, query: str = ""):
    headers = {"x-api-key": api_key} if api_key is not None else {}
    return client.get(f"/integration/users/{external_id}/job-matches{query}", headers=headers)


@pytest.fixture(scope="function")
def mocked_find_matches(client: TestClient, mocked_service: AsyncMock,
                        monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """The matching itself is tested with the jobs page; here the route finds the user and maps the result."""
    mocked_service.get_user_id.return_value = "user-1"
    given_find_matches = AsyncMock()
    monkeypatch.setattr(integration_routes_module, "find_matches_for_user", given_find_matches)
    monkeypatch.setattr(integration_routes_module, "get_matching_service", lambda: object())
    for given_dependency in (jobs_routes_module._get_user_profile_repository,  # pylint: disable=protected-access
                             jobs_routes_module._get_programme_skills_repository,  # pylint: disable=protected-access
                             get_job_preferences_service):
        client.app.dependency_overrides[given_dependency] = lambda: object()
    return given_find_matches


class TestJobMatchesRoute:
    def test_job_matches(self, client: TestClient, mocked_service: AsyncMock, mocked_find_matches: AsyncMock):
        # GIVEN the user has skills and the matching finds a job
        mocked_find_matches.return_value = MatchedJobsResponse(skills_source="s&i", matches=[
            MatchedJobDocument(uuid="job-1", opportunity_title="Cocinero", employer="Acme", location="San Pedro Sula",
                               final_score=0.42, rank=1, matched_skills=["cocinar productos vegetales"])])

        # WHEN the platform fetches the job matches of the user
        actual = _get_job_matches(client, "ext-1")

        # THEN the matches are for the user behind the external id
        assert actual.status_code == HTTPStatus.OK
        mocked_service.get_user_id.assert_awaited_once_with("ext-1")
        assert mocked_find_matches.await_args.kwargs["user_id"] == "user-1"
        # AND the body says the profile is ready, and shows the job, the score and the skills it matched on
        actual_body = actual.json()
        assert actual_body["external_id"] == "ext-1"
        assert actual_body["profile_status"] == "ready"
        assert actual_body["skills_source"] == "s&i"
        assert actual_body["matches"][0]["opportunity_title"] == "Cocinero"
        assert actual_body["matches"][0]["final_score"] == 0.42
        assert actual_body["matches"][0]["matched_skills"] == ["cocinar productos vegetales"]

    def test_user_without_skills_gets_no_profile_not_just_an_empty_list(
            self, client: TestClient, mocked_find_matches: AsyncMock):
        # GIVEN the user has no skills report yet
        mocked_find_matches.return_value = MatchedJobsResponse(skills_source="none", matches=[])

        # WHEN the platform fetches the job matches
        actual = _get_job_matches(client, "ext-1")

        # THEN it is told there is no profile yet
        assert actual.status_code == HTTPStatus.OK
        assert actual.json()["profile_status"] == "no_profile"
        assert actual.json()["matches"] == []

    def test_user_with_skills_and_no_matching_jobs_is_ready_with_no_matches(
            self, client: TestClient, mocked_find_matches: AsyncMock):
        # GIVEN the user has skills, and no job matches
        mocked_find_matches.return_value = MatchedJobsResponse(skills_source="s&i", matches=[])

        # WHEN the platform fetches the job matches
        actual = _get_job_matches(client, "ext-1")

        # THEN it is a ready profile, so the empty list means there are no jobs
        assert actual.json()["profile_status"] == "ready"
        assert actual.json()["matches"] == []

    def test_limit_is_forwarded(self, client: TestClient, mocked_find_matches: AsyncMock):
        mocked_find_matches.return_value = MatchedJobsResponse(skills_source="s&i", matches=[])

        _get_job_matches(client, "ext-1", query="?limit=5")

        assert mocked_find_matches.await_args.kwargs["limit"] == 5

    @pytest.mark.parametrize("given_query", ["?limit=0", "?limit=101"])
    def test_limit_out_of_range_is_422(self, client: TestClient, mocked_find_matches: AsyncMock, given_query: str):
        actual = _get_job_matches(client, "ext-1", query=given_query)

        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mocked_find_matches.assert_not_called()

    def test_unknown_user_is_404(self, client: TestClient, mocked_service: AsyncMock,
                                 mocked_find_matches: AsyncMock):
        mocked_service.get_user_id.side_effect = ExternalUserNotFoundError()

        actual = _get_job_matches(client, "ext-1")

        assert actual.status_code == HTTPStatus.NOT_FOUND
        mocked_find_matches.assert_not_called()

    def test_matching_service_failure_is_502(self, client: TestClient, mocked_find_matches: AsyncMock):
        mocked_find_matches.side_effect = MatchingServiceError("down")

        actual = _get_job_matches(client, "ext-1")

        assert actual.status_code == HTTPStatus.BAD_GATEWAY
        assert actual.json()["detail"]

    @pytest.mark.parametrize("given_api_key", [None, "wrong-key"])
    def test_missing_or_wrong_api_key_is_rejected(self, client: TestClient, mocked_service: AsyncMock,
                                                  mocked_find_matches: AsyncMock, given_api_key: str | None):
        actual = _get_job_matches(client, "ext-1", given_api_key)

        assert actual.status_code in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN)
        mocked_service.get_user_id.assert_not_called()
        mocked_find_matches.assert_not_called()


class TestExchangeRoute:
    def test_valid_link(self, client: TestClient, mocked_service: AsyncMock):
        # GIVEN the service accepts the link
        mocked_service.exchange_link.return_value = HandoffExchangeResponse(custom_token="custom-token",  # nosec B106 # test fixture
                                                                            action=HandoffAction.CREATE)

        # WHEN the frontend exchanges it, without credentials
        actual = client.post("/handoff/exchange", json={"token": "abc"})

        # THEN it gets the custom token and the action
        assert actual.status_code == HTTPStatus.OK
        assert actual.json() == {"custom_token": "custom-token", "action": "create"}
        mocked_service.exchange_link.assert_awaited_once_with("abc")

    def test_invalid_link_is_401(self, client: TestClient, mocked_service: AsyncMock):
        mocked_service.exchange_link.side_effect = InvalidHandoffLinkError()
        actual = client.post("/handoff/exchange", json={"token": "abc"})
        assert actual.status_code == HTTPStatus.UNAUTHORIZED

    def test_missing_token_is_422(self, client: TestClient, mocked_service: AsyncMock):
        actual = client.post("/handoff/exchange", json={})
        assert actual.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
        mocked_service.exchange_link.assert_not_called()
