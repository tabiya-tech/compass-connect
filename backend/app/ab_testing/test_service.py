import pytest

from app.ab_testing.service import NoOpABTestingService
from app.ab_testing.types import ABTestAttributes, Assignment

GIVEN_KEY = "given_ab_test"
GIVEN_FALLBACK = "FALLBACK"


class TestNoOpABTestingService:
    @pytest.mark.asyncio
    async def test_gives_the_fallback(self):
        # GIVEN no A/B tests are configured
        service = NoOpABTestingService()
        given_attributes = ABTestAttributes(user_id="user-1", session_id=1, signed_up_at=None)

        # WHEN a user is assigned
        actual = await service.get_arm(GIVEN_KEY, given_attributes, fallback_arm=GIVEN_FALLBACK)

        # THEN they get the fallback, outside the A/B test
        assert actual == Assignment(ab_test_key=GIVEN_KEY, arm=GIVEN_FALLBACK, in_ab_test=False,
                                    sticky=False)

    @pytest.mark.asyncio
    async def test_has_no_assignments(self):
        # GIVEN no A/B tests are configured
        service = NoOpABTestingService()

        # WHEN a user's assignments are requested
        actual = await service.get_assignments(ABTestAttributes(user_id="user-1", session_id=1, signed_up_at=None))

        # THEN there are none
        assert actual == {}
