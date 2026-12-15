import sys
from collections.abc import Awaitable, Iterator
from unittest.mock import AsyncMock

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import ABTestConfig
from app.ab_testing.lifecycle import record_exposures_as_metric_events, start_ab_testing, stop_ab_testing
from app.ab_testing.service import NoOpABTestingService, get_ab_testing_service, set_ab_testing_service
from app.ab_testing.types import AssignmentUnit, Exposure
from app.metrics.common import hash_metric_value
from app.metrics.constants import EventType
from app.metrics.services.service import IMetricsService
from app.metrics.types import ABTestExposureEvent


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
        await start_ab_testing(given_ab_tests, await in_memory_application_database,
                               AsyncMock(spec=IMetricsService))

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
        await start_ab_testing({}, await in_memory_application_database, AsyncMock(spec=IMetricsService))

        # THEN everyone gets the fallback arm
        assert isinstance(get_ab_testing_service(), NoOpABTestingService)
        # AND GrowthBook was not loaded
        assert "growthbook" not in sys.modules


class TestRecordExposuresAsMetricEvents:
    @pytest.mark.asyncio
    @pytest.mark.usefixtures("setup_application_config")
    @pytest.mark.parametrize("given_unit, given_session_id", [
        (AssignmentUnit.USER, None),
        (AssignmentUnit.SESSION, 42),
    ])
    async def test_records_an_exposure_as_an_anonymized_metric_event(
            self, given_unit: AssignmentUnit, given_session_id: int | None):
        # GIVEN an exposure
        given_exposure = Exposure(ab_test_key="given_ab_test", arm="ARM_A", bucket_version=2, unit=given_unit,
                                  user_id="user-1", session_id=given_session_id)
        metrics_service = AsyncMock(spec=IMetricsService)

        # WHEN it is recorded
        await record_exposures_as_metric_events(metrics_service)(given_exposure)

        # THEN it is recorded as an A/B test exposure metric event
        metrics_service.record_event.assert_awaited_once()
        actual: ABTestExposureEvent = metrics_service.record_event.await_args.args[0]
        assert actual.event_type == EventType.AB_TEST_EXPOSURE
        assert (actual.ab_test_key, actual.arm, actual.bucket_version, actual.unit) == (
            given_exposure.ab_test_key, given_exposure.arm, given_exposure.bucket_version, given_unit.value)
        # AND the user and session are anonymized
        assert actual.anonymized_user_id == hash_metric_value(given_exposure.user_id)
        assert actual.anonymized_session_id == (
            hash_metric_value(str(given_session_id)) if given_session_id is not None else None)
