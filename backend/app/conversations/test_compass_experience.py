from unittest.mock import AsyncMock

import pytest

from app.context_vars import compass_experience_ctx_var
from app.conversations.compass_experience import COMPASS_EXPERIENCE_EXPERIMENT_KEY, resolve_compass_experience
from app.conversations.types import CompassExperience
from features.compass_lite.assignment import set_compass_experience_assigner


@pytest.fixture
def user_preferences_repository() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def assigner():
    _assigner = AsyncMock()
    set_compass_experience_assigner(_assigner)
    yield _assigner
    set_compass_experience_assigner(None)


class TestResolveCompassExperience:
    @pytest.mark.asyncio
    async def test_assigns_and_stores_an_arm_when_none_is_stored(self, user_preferences_repository: AsyncMock,
                                                                 assigner: AsyncMock):
        # GIVEN a user with no stored arm
        given_user_id = "user-1"
        # AND the assigner hands out the lite arm
        given_arm = CompassExperience.LITE
        assigner.draw.return_value = given_arm

        # WHEN the arm is resolved
        actual = await resolve_compass_experience(user_id=given_user_id, experiments={},
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the assigned arm is returned
        assert actual == given_arm
        # AND it is stored for the user
        user_preferences_repository.set_experiment_by_user_id.assert_awaited_once_with(
            given_user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, given_arm.value)
        # AND the request is tagged with it
        assert compass_experience_ctx_var.get() == given_arm.value

    @pytest.mark.asyncio
    async def test_stored_arm_wins(self, user_preferences_repository: AsyncMock, assigner: AsyncMock):
        # GIVEN a user already stored in the lite arm
        given_stored = CompassExperience.LITE
        given_experiments = {COMPASS_EXPERIENCE_EXPERIMENT_KEY: given_stored.value}

        # WHEN the arm is resolved
        actual = await resolve_compass_experience(user_id="user-1", experiments=given_experiments,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the stored arm is kept
        assert actual == given_stored
        # AND no new arm is drawn or written
        assigner.draw.assert_not_awaited()
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_classic_when_the_feature_is_disabled(self, user_preferences_repository: AsyncMock):
        # GIVEN the compass_lite feature is not enabled
        set_compass_experience_assigner(None)

        # WHEN the arm is resolved for a user with no stored arm
        actual = await resolve_compass_experience(user_id="user-1", experiments=None,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the user gets classic
        assert actual == CompassExperience.CLASSIC
        # AND nothing is written
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failed_store_falls_back_to_classic(self, user_preferences_repository: AsyncMock,
                                                        assigner: AsyncMock):
        # GIVEN the assigner hands out the lite arm
        assigner.draw.return_value = CompassExperience.LITE
        # AND storing it fails
        user_preferences_repository.set_experiment_by_user_id.side_effect = Exception("db down")

        # WHEN the arm is resolved
        actual = await resolve_compass_experience(user_id="user-1", experiments={},
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the request does not fail, and the user gets classic until an arm is stored
        assert actual == CompassExperience.CLASSIC
