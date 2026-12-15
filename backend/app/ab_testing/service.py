"""
The interface backend code uses to get the arm of an A/B test, and the accessor for the running service.

Nothing here imports GrowthBook: with no A/B tests configured, callers get the no-op service and GrowthBook is never
loaded. The GrowthBook implementation is in `growthbook_service.py`, which only `lifecycle.py` imports.
"""

from abc import ABC, abstractmethod

from app.ab_testing.types import ABTestAttributes, ABTestKey, ArmKey, Assignment


class IABTestingService(ABC):
    """Tells backend code which arm of an A/B test a user gets."""

    @abstractmethod
    async def get_arm(self, ab_test_key: ABTestKey, attributes: ABTestAttributes, *,
                      fallback_arm: ArmKey) -> Assignment:
        """
        Never raises: on any problem the user gets a default arm, outside the A/B test.

        :param ab_test_key: The A/B test, as configured.
        :param attributes: The user the arm is for.
        :param fallback_arm: What the user gets when the A/B test is not configured. When it is configured, its
                             `default_arm` is used instead.
        :return: the user's arm, and whether they take part in the A/B test.
        """
        raise NotImplementedError

    @abstractmethod
    async def get_assignments(self, attributes: ABTestAttributes) -> dict[ABTestKey, Assignment]:
        """
        Never raises. Used to tell the frontend the user's arms, so it can render each one.

        :param attributes: The user the arms are for.
        :return: the user's assignment in every configured A/B test, by A/B test key.
        """
        raise NotImplementedError

    async def close(self) -> None:
        """Release resources. Called on shutdown."""


class NoOpABTestingService(IABTestingService):
    """Used when no A/B tests are configured: everyone gets the fallback arm."""

    async def get_arm(self, ab_test_key: ABTestKey, attributes: ABTestAttributes, *,
                      fallback_arm: ArmKey) -> Assignment:
        return Assignment.not_in_ab_test(ab_test_key, fallback_arm)

    async def get_assignments(self, attributes: ABTestAttributes) -> dict[ABTestKey, Assignment]:
        return {}


_service: IABTestingService = NoOpABTestingService()


def set_ab_testing_service(service: IABTestingService) -> None:
    """Set on startup by `lifecycle.start_ab_testing`, and reset to the no-op on shutdown."""
    global _service  # pylint: disable=global-statement
    _service = service


def get_ab_testing_service() -> IABTestingService:
    """:return: the service, or a no-op that always gives the fallback arm when no A/B tests are configured."""
    return _service
