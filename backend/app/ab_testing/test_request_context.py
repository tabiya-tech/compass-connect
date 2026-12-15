from collections.abc import Iterator
from datetime import datetime, timezone
from types import MappingProxyType
from unittest.mock import AsyncMock

import pytest
import sentry_sdk

from app.ab_testing.request_context import bind_ab_tests, bind_ab_tests_of_user, sentry_tag
from app.ab_testing.service import IABTestingService, NoOpABTestingService, set_ab_testing_service
from app.ab_testing.types import ABTestAttributes, ABTestKey, ArmKey, Assignment
from app.context_vars import ab_tests_ctx_var
from app.users.repositories import IUserPreferenceRepository
from app.users.sensitive_personal_data.types import SensitivePersonalDataRequirement
from app.users.types import UserPreferences

GIVEN_USER_ID = "user-1"
GIVEN_SESSION_ID = 42
GIVEN_SIGNUP = datetime(2027, 1, 20, tzinfo=timezone.utc)

GIVEN_ASSIGNMENTS = {
    "running": Assignment(ab_test_key="running", arm="ARM_A", in_ab_test=True, sticky=True),
    "not_targeted": Assignment.not_in_ab_test("not_targeted", "CONTROL"),
}


class _StubABTestingService(IABTestingService):
    """Gives every user the same assignments, and remembers who asked."""

    def __init__(self, assignments: dict[ABTestKey, Assignment] | Exception) -> None:
        self.assignments = assignments
        self.requested_for: list[ABTestAttributes] = []

    async def get_arm(self, ab_test_key: ABTestKey, attributes: ABTestAttributes, *,
                      fallback_arm: ArmKey) -> Assignment:
        raise NotImplementedError

    async def get_assignments(self, attributes: ABTestAttributes) -> dict[ABTestKey, Assignment]:
        self.requested_for.append(attributes)
        if isinstance(self.assignments, Exception):
            raise self.assignments
        return self.assignments


@pytest.fixture(autouse=True)
def reset() -> Iterator[None]:
    yield
    set_ab_testing_service(NoOpABTestingService())
    ab_tests_ctx_var.set(MappingProxyType({}))


def _preferences() -> UserPreferences:
    return UserPreferences(language="en", invitation_code="foo", accepted_tc=GIVEN_SIGNUP, sessions=[GIVEN_SESSION_ID],
                           sensitive_personal_data_requirement=SensitivePersonalDataRequirement.NOT_REQUIRED)


class TestBindABTests:
    @pytest.mark.asyncio
    async def test_binds_the_arms_of_the_ab_tests_the_user_takes_part_in(self):
        # GIVEN a user who takes part in one A/B test, and not in another
        service = _StubABTestingService(GIVEN_ASSIGNMENTS)
        set_ab_testing_service(service)

        with sentry_sdk.isolation_scope() as scope:
            # WHEN their A/B tests are bound to the request
            await bind_ab_tests(GIVEN_USER_ID, GIVEN_SESSION_ID, GIVEN_SIGNUP)

            # THEN the A/B test they take part in is bound, with its arm, and the other is not
            assert ab_tests_ctx_var.get() == {"running": GIVEN_ASSIGNMENTS["running"].arm}
            # AND Sentry events are tagged with it, and not with the other
            assert scope._tags[sentry_tag("running")] == GIVEN_ASSIGNMENTS["running"].arm  # pylint: disable=protected-access
            assert sentry_tag("not_targeted") not in scope._tags  # pylint: disable=protected-access
        # AND they were assigned as that user, in that session, with their signup time
        assert service.requested_for == [ABTestAttributes(
            user_id=GIVEN_USER_ID, session_id=GIVEN_SESSION_ID, signed_up_at=GIVEN_SIGNUP)]

    @pytest.mark.asyncio
    async def test_binds_nothing_when_no_ab_tests_are_configured(self):
        # GIVEN no A/B tests are configured (the no-op service)
        with sentry_sdk.isolation_scope() as scope:
            # WHEN a user's A/B tests are bound to the request
            await bind_ab_tests(GIVEN_USER_ID, GIVEN_SESSION_ID, GIVEN_SIGNUP)

            # THEN nothing is bound or tagged
            assert ab_tests_ctx_var.get() == {}
            assert not [tag for tag in scope._tags if tag.startswith("ab_test.")]  # pylint: disable=protected-access

    @pytest.mark.asyncio
    async def test_a_failure_does_not_fail_the_request(self, caplog: pytest.LogCaptureFixture):
        # GIVEN the assignments cannot be read
        set_ab_testing_service(_StubABTestingService(Exception("db down")))

        # WHEN a user's A/B tests are bound to the request
        await bind_ab_tests(GIVEN_USER_ID, GIVEN_SESSION_ID, GIVEN_SIGNUP)

        # THEN nothing is bound, and the failure is logged rather than raised
        assert ab_tests_ctx_var.get() == {}
        assert "Failed to bind the A/B test arms" in caplog.text


class TestBindABTestsOfUser:
    @pytest.mark.asyncio
    async def test_looks_up_when_the_user_signed_up(self):
        # GIVEN a user who signed up at a given time
        service = _StubABTestingService(GIVEN_ASSIGNMENTS)
        set_ab_testing_service(service)
        repository = AsyncMock(spec=IUserPreferenceRepository)
        repository.get_user_preference_by_user_id.return_value = _preferences()

        # WHEN their A/B tests are bound to the request
        await bind_ab_tests_of_user(GIVEN_USER_ID, None, repository)

        # THEN they are assigned with their signup time
        assert service.requested_for == [ABTestAttributes(user_id=GIVEN_USER_ID, session_id=None,
                                                          signed_up_at=GIVEN_SIGNUP)]
        assert ab_tests_ctx_var.get() == {"running": GIVEN_ASSIGNMENTS["running"].arm}

    @pytest.mark.asyncio
    async def test_a_failed_lookup_does_not_fail_the_request(self, caplog: pytest.LogCaptureFixture):
        # GIVEN the user cannot be looked up
        set_ab_testing_service(_StubABTestingService(GIVEN_ASSIGNMENTS))
        repository = AsyncMock(spec=IUserPreferenceRepository)
        repository.get_user_preference_by_user_id.side_effect = Exception("db down")

        # WHEN their A/B tests are bound to the request
        await bind_ab_tests_of_user(GIVEN_USER_ID, None, repository)

        # THEN nothing is bound, and the failure is logged rather than raised
        assert ab_tests_ctx_var.get() == {}
        assert "Failed to look up the user for the A/B test arms" in caplog.text
