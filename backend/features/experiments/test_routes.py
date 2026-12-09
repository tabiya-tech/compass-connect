from collections.abc import Iterator
from datetime import datetime, timezone
from http import HTTPStatus
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.users.auth import UserInfo
from app.users.get_user_preferences_repository import get_user_preferences_repository
from app.users.repositories import IUserPreferenceRepository
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from app.users.types import UserPreferences
from common_libs.test_utilities.mock_auth import MockAuth
from features.experiments.routes import get_experiments_router
from features.experiments.service import IExperimentService, NoOpExperimentService, set_experiment_service
from features.experiments.types import Assignment, ExperimentAttributes, ExperimentKey, VariantKey

GIVEN_SESSION_ID = 42
GIVEN_SIGNUP = datetime(2027, 1, 20, tzinfo=timezone.utc)


class _StubExperimentService(IExperimentService):
    """Gives every user the same assignments, and remembers who asked."""

    def __init__(self, assignments: dict[ExperimentKey, Assignment]) -> None:
        self.assignments = assignments
        self.requested_for: list[ExperimentAttributes] = []

    async def get_variant(self, experiment_key: ExperimentKey, attributes: ExperimentAttributes, *,
                          fallback_variant: VariantKey) -> Assignment:
        raise NotImplementedError

    async def get_assignments(self, attributes: ExperimentAttributes) -> dict[ExperimentKey, Assignment]:
        self.requested_for.append(attributes)
        return self.assignments


GIVEN_ASSIGNMENTS = {
    "running": Assignment(experiment_key="running", variant="VARIANT_A", in_experiment=True, sticky=True),
    "not_targeted": Assignment.not_in_experiment("not_targeted", "CONTROL"),
}


@pytest.fixture(autouse=True)
def reset_service() -> Iterator[None]:
    yield
    set_experiment_service(NoOpExperimentService())


def _client(preferences: UserPreferences | None) -> tuple[TestClient, UserInfo]:
    auth = MockAuth()
    repository = AsyncMock(spec=IUserPreferenceRepository)
    repository.get_user_preference_by_user_id.return_value = preferences
    app = FastAPI()
    app.include_router(get_experiments_router(auth))
    app.dependency_overrides[get_user_preferences_repository] = lambda: repository
    return TestClient(app), auth.mocked_user


def _preferences(sessions: list[int]) -> UserPreferences:
    return UserPreferences(language="en", invitation_code="foo", accepted_tc=GIVEN_SIGNUP, sessions=sessions,
                           sensitive_personal_data_requirement=SensitivePersonalDataRequirement.NOT_REQUIRED)


class TestGetAssignments:
    def test_returns_the_users_assignments_for_their_session(self):
        # GIVEN a user who owns the session, and experiments they are assigned in
        service = _StubExperimentService(GIVEN_ASSIGNMENTS)
        set_experiment_service(service)
        client, given_user = _client(_preferences(sessions=[GIVEN_SESSION_ID]))

        # WHEN they request their assignments for the session
        response = client.get("/assignments", params={"session_id": GIVEN_SESSION_ID})

        # THEN each experiment's variant is returned
        assert response.status_code == HTTPStatus.OK
        assert response.json() == {
            key: {"variant": assignment.variant, "in_experiment": assignment.in_experiment}
            for key, assignment in GIVEN_ASSIGNMENTS.items()}
        # AND they were assigned as that user, in that session, with their signup time
        assert service.requested_for == [ExperimentAttributes(
            user_id=given_user.user_id, session_id=GIVEN_SESSION_ID, signed_up_at=GIVEN_SIGNUP)]

    def test_without_a_session_assigns_the_user_only(self):
        # GIVEN a user with experiments
        service = _StubExperimentService(GIVEN_ASSIGNMENTS)
        set_experiment_service(service)
        client, given_user = _client(_preferences(sessions=[]))

        # WHEN they request their assignments without a session
        response = client.get("/assignments")

        # THEN they are assigned without a session
        assert response.status_code == HTTPStatus.OK
        assert service.requested_for == [ExperimentAttributes(
            user_id=given_user.user_id, session_id=None, signed_up_at=GIVEN_SIGNUP)]

    @pytest.mark.parametrize("given_preferences", [
        pytest.param(_preferences(sessions=[GIVEN_SESSION_ID + 1]), id="session of another user"),
        pytest.param(None, id="user without preferences"),
    ])
    def test_forbids_a_session_the_user_does_not_own(self, given_preferences: UserPreferences | None):
        # GIVEN a user who does not own the session
        service = _StubExperimentService(GIVEN_ASSIGNMENTS)
        set_experiment_service(service)
        client, _ = _client(given_preferences)

        # WHEN they request assignments for it
        response = client.get("/assignments", params={"session_id": GIVEN_SESSION_ID})

        # THEN it is forbidden, and nobody is assigned
        assert response.status_code == HTTPStatus.FORBIDDEN
        assert service.requested_for == []

    def test_returns_no_assignments_when_the_feature_is_off(self):
        # GIVEN the experiments feature is off (the no-op service)
        client, _ = _client(_preferences(sessions=[GIVEN_SESSION_ID]))

        # WHEN a user requests their assignments
        response = client.get("/assignments", params={"session_id": GIVEN_SESSION_ID})

        # THEN there are none
        assert response.status_code == HTTPStatus.OK
        assert response.json() == {}
