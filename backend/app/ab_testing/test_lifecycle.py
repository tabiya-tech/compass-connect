import sys
from collections.abc import Awaitable, Iterator

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import ABTestConfig
from app.ab_testing.lifecycle import start_ab_testing, stop_ab_testing
from app.ab_testing.service import NoOpABTestingService, get_ab_testing_service, set_ab_testing_service


def _loads_growthbook(module: str) -> bool:
    """:return: whether the module is GrowthBook, or one of ours that imports it."""
    return (module == "growthbook" or module.startswith("growthbook.")
            or module in ("app.ab_testing.growthbook_service", "app.ab_testing.sticky_bucket_service"))


@pytest.fixture(autouse=True)
def reset_service() -> Iterator[None]:
    yield
    set_ab_testing_service(NoOpABTestingService())


class TestABTestingLifecycle:
    @pytest.mark.asyncio
    async def test_runs_the_configured_ab_tests_with_growthbook(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an A/B test is configured
        given_ab_tests = {"given_ab_test": ABTestConfig.model_validate(
            {"default_arm": "CONTROL", "arms": {"CONTROL": 0.5, "ARM_A": 0.5}})}

        # WHEN A/B testing starts
        await start_ab_testing(given_ab_tests, await in_memory_application_database)

        # THEN arms are assigned with GrowthBook
        # (imported here: importing it at the top would load GrowthBook for the other test too)
        from app.ab_testing.growthbook_service import GrowthBookABTestingService  # pylint: disable=import-outside-toplevel
        assert isinstance(get_ab_testing_service(), GrowthBookABTestingService)

        # AND WHEN it stops
        await stop_ab_testing()

        # THEN the no-op service is back
        assert isinstance(get_ab_testing_service(), NoOpABTestingService)

    @pytest.mark.asyncio
    async def test_no_ab_tests_keeps_the_no_op_and_does_not_load_growthbook(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase], monkeypatch: pytest.MonkeyPatch):
        # GIVEN no A/B tests are configured, and GrowthBook is not loaded yet
        for module in [name for name in sys.modules if _loads_growthbook(name)]:
            monkeypatch.delitem(sys.modules, module)

        # WHEN A/B testing starts
        await start_ab_testing({}, await in_memory_application_database)

        # THEN everyone gets the fallback arm
        assert isinstance(get_ab_testing_service(), NoOpABTestingService)
        # AND GrowthBook was not loaded
        assert "growthbook" not in sys.modules
