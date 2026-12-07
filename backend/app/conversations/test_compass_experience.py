from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest

from app.context_vars import compass_experience_ctx_var
from app.conversations.compass_experience import resolve_compass_experience
from features.compass_lite.experiment_service import set_compass_experiment_service
from features.compass_lite.types import COMPASS_EXPERIENCE_EXPERIMENT_KEY, CLASSIC_VARIANT, \
    CompassExperienceAssignment


@pytest.fixture
def user_preferences_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def experiment_service() -> Iterator[AsyncMock]:
    service = AsyncMock()
    set_compass_experiment_service(service)
    yield service
    set_compass_experiment_service(None)


class TestResolveCompassExperience:
    @pytest.mark.asyncio
    async def test_copies_a_new_bucket_to_the_user_preferences(self, user_preferences_repository: AsyncMock,
                                                               experiment_service: AsyncMock):
        # GIVEN the user is assigned a bucket they do not have in their preferences yet
        given_user_id = "user-1"
        given_assignment = CompassExperienceAssignment(variant="grid_s3_b_d3", in_experiment=True, sticky=False)
        experiment_service.assign.return_value = given_assignment

        # WHEN the bucket is resolved
        actual = await resolve_compass_experience(user_id=given_user_id, session_id=1, experiments={},
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the assignment is returned
        assert actual == given_assignment
        # AND copied to the user's preferences, so metric events carry it
        user_preferences_repository.set_experiment_by_user_id.assert_awaited_once_with(
            given_user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, given_assignment.variant)
        # AND the request is tagged with it
        assert compass_experience_ctx_var.get() == given_assignment.variant

    @pytest.mark.asyncio
    async def test_does_not_rewrite_an_unchanged_bucket(self, user_preferences_repository: AsyncMock,
                                                        experiment_service: AsyncMock):
        # GIVEN the user's preferences already have their bucket
        given_assignment = CompassExperienceAssignment(variant="grid_s3_b_d3", in_experiment=True, sticky=True)
        experiment_service.assign.return_value = given_assignment
        given_experiments = {COMPASS_EXPERIENCE_EXPERIMENT_KEY: given_assignment.variant}

        # WHEN the bucket is resolved
        actual = await resolve_compass_experience(user_id="user-1", session_id=1, experiments=given_experiments,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN it is returned without writing the preferences again
        assert actual == given_assignment
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_classic_when_the_feature_is_disabled(self, user_preferences_repository: AsyncMock):
        # GIVEN the compass_lite feature is not enabled
        set_compass_experiment_service(None)

        # WHEN the bucket is resolved
        actual = await resolve_compass_experience(user_id="user-1", session_id=1, experiments=None,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the user gets classic, outside the experiment
        assert actual.variant == CLASSIC_VARIANT
        assert not actual.in_experiment
        # AND nothing is written
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_classic_when_assignment_fails(self, user_preferences_repository: AsyncMock,
                                                 experiment_service: AsyncMock):
        # GIVEN assignment fails
        experiment_service.assign.side_effect = Exception("db down")

        # WHEN the bucket is resolved
        actual = await resolve_compass_experience(user_id="user-1", session_id=1, experiments={},
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the request does not fail, and the user gets classic for this message
        assert actual.variant == CLASSIC_VARIANT
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_keeps_the_bucket_when_copying_it_fails(self, user_preferences_repository: AsyncMock,
                                                          experiment_service: AsyncMock):
        # GIVEN the user is assigned a bucket
        given_assignment = CompassExperienceAssignment(variant="grid_s3_b_d6", in_experiment=True, sticky=False)
        experiment_service.assign.return_value = given_assignment
        # AND copying it to the preferences fails
        user_preferences_repository.set_experiment_by_user_id.side_effect = Exception("db down")

        # WHEN the bucket is resolved
        actual = await resolve_compass_experience(user_id="user-1", session_id=1, experiments={},
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the user still gets their bucket (GrowthBook keeps it), only the copy is retried on the next message
        assert actual == given_assignment
