import pytest

from features.experiments.service import NoOpExperimentService
from features.experiments.types import Assignment, ExperimentAttributes

GIVEN_KEY = "given_experiment"
GIVEN_FALLBACK = "FALLBACK"


class TestNoOpExperimentService:
    @pytest.mark.asyncio
    async def test_gives_the_fallback(self):
        # GIVEN the experiments feature is off
        service = NoOpExperimentService()
        given_attributes = ExperimentAttributes(user_id="user-1", session_id=1, signed_up_at=None)

        # WHEN a user is assigned
        actual = await service.get_variant(GIVEN_KEY, given_attributes, fallback_variant=GIVEN_FALLBACK)

        # THEN they get the fallback, outside the experiment
        assert actual == Assignment(experiment_key=GIVEN_KEY, variant=GIVEN_FALLBACK, in_experiment=False,
                                    sticky=False)

    @pytest.mark.asyncio
    async def test_has_no_assignments(self):
        # GIVEN the experiments feature is off
        service = NoOpExperimentService()

        # WHEN a user's assignments are requested
        actual = await service.get_assignments(ExperimentAttributes(user_id="user-1", session_id=1, signed_up_at=None))

        # THEN there are none
        assert actual == {}
