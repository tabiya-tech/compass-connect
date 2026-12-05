from unittest.mock import AsyncMock

import pytest

from app.context_vars import compass_experience_ctx_var
from app.conversations.compass_experience import COMPASS_EXPERIENCE_EXPERIMENT_KEY, resolve_compass_experience
from app.conversations.types import CompassExperience


@pytest.fixture
def user_preferences_repository() -> AsyncMock:
    return AsyncMock()


class TestResolveCompassExperience:
    @pytest.mark.asyncio
    async def test_stores_the_requested_variant_when_none_is_stored(self, user_preferences_repository: AsyncMock):
        # GIVEN a user with no stored variant
        given_user_id = "user-1"
        # AND the frontend requests the lite variant
        given_requested = CompassExperience.LITE

        # WHEN the variant is resolved
        actual = await resolve_compass_experience(user_id=given_user_id, experiments={}, requested=given_requested,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the requested variant is returned
        assert actual == given_requested
        # AND it is stored for the user
        user_preferences_repository.set_experiment_by_user_id.assert_awaited_once_with(
            given_user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, given_requested.value)
        # AND the request is tagged with it
        assert compass_experience_ctx_var.get() == given_requested.value

    @pytest.mark.asyncio
    async def test_stored_variant_wins_over_the_requested_one(self, user_preferences_repository: AsyncMock):
        # GIVEN a user already stored in the classic arm
        given_stored = CompassExperience.CLASSIC
        given_experiments = {COMPASS_EXPERIENCE_EXPERIMENT_KEY: given_stored.value}

        # WHEN the frontend now requests the lite variant
        actual = await resolve_compass_experience(user_id="user-1", experiments=given_experiments,
                                                  requested=CompassExperience.LITE,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the stored variant is kept
        assert actual == given_stored
        # AND nothing is written
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_defaults_to_classic_when_nothing_is_stored_or_requested(self, user_preferences_repository: AsyncMock):
        # GIVEN a user with no stored variant and no requested variant
        # WHEN the variant is resolved
        actual = await resolve_compass_experience(user_id="user-1", experiments=None, requested=None,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the user gets classic
        assert actual == CompassExperience.CLASSIC
        # AND nothing is written
        user_preferences_repository.set_experiment_by_user_id.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failed_store_does_not_fail_the_request(self, user_preferences_repository: AsyncMock):
        # GIVEN storing the variant fails
        user_preferences_repository.set_experiment_by_user_id.side_effect = Exception("db down")
        given_requested = CompassExperience.LITE

        # WHEN the variant is resolved
        actual = await resolve_compass_experience(user_id="user-1", experiments={}, requested=given_requested,
                                                  user_preferences_repository=user_preferences_repository)

        # THEN the requested variant is still used
        assert actual == given_requested
