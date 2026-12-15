"""Starts A/B testing on backend startup and stops it on shutdown."""

import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import ABTestsConfig
from app.ab_testing.service import NoOpABTestingService, get_ab_testing_service, set_ab_testing_service
from app.ab_testing.types import Exposure, ExposureRecorder
from app.metrics.services.service import IMetricsService
from app.metrics.types import ABTestExposureEvent

logger = logging.getLogger(__name__)


def record_exposures_as_metric_events(metrics_service: IMetricsService) -> ExposureRecorder:
    """
    :return: records each exposure as an `ABTestExposureEvent`, of which the metrics DB keeps the first per user (or
             session). The metrics service logs its errors rather than raising them.
    """

    async def _record(exposure: Exposure) -> None:
        await metrics_service.record_event(ABTestExposureEvent(
            user_id=exposure.user_id,
            ab_test_key=exposure.ab_test_key,
            arm=exposure.arm,
            bucket_version=exposure.bucket_version,
            unit=exposure.unit.value,
            session_id=exposure.session_id))

    return _record


async def start_ab_testing(ab_tests: ABTestsConfig, application_db: AsyncIOMotorDatabase[dict[str, Any]],
                           metrics_service: IMetricsService) -> None:
    """
    Runs the configured A/B tests with GrowthBook, recording each user's first exposure to them in the metrics. With
    none configured, the no-op service stays and GrowthBook is not loaded.
    """
    if not ab_tests:
        logger.info("A/B testing: no A/B tests configured")
        return

    # imported here, so GrowthBook is only loaded when there are A/B tests to run
    # pylint: disable=import-outside-toplevel
    from app.ab_testing.growthbook_service import GrowthBookABTestingService
    from app.ab_testing.sticky_bucket_service import MongoStickyBucketService

    set_ab_testing_service(await GrowthBookABTestingService.create(
        ab_tests, MongoStickyBucketService(application_db), record_exposures_as_metric_events(metrics_service)))
    logger.info("A/B testing: running A/B tests %s", list(ab_tests))


async def stop_ab_testing() -> None:
    """Waits for pending assignment and exposure writes, then goes back to the no-op service."""
    service = get_ab_testing_service()
    set_ab_testing_service(NoOpABTestingService())
    await service.close()
