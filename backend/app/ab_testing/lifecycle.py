"""Starts A/B testing on backend startup and stops it on shutdown."""

import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.ab_testing.config import ABTestsConfig
from app.ab_testing.service import NoOpABTestingService, get_ab_testing_service, set_ab_testing_service

logger = logging.getLogger(__name__)


async def start_ab_testing(ab_tests: ABTestsConfig, application_db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """
    Runs the configured A/B tests with GrowthBook. With none configured, the no-op service stays and GrowthBook is
    not loaded.
    """
    if not ab_tests:
        logger.info("A/B testing: no A/B tests configured")
        return

    # imported here, so GrowthBook is only loaded when there are A/B tests to run
    # pylint: disable=import-outside-toplevel
    from app.ab_testing.growthbook_service import GrowthBookABTestingService
    from app.ab_testing.sticky_bucket_service import MongoStickyBucketService

    set_ab_testing_service(await GrowthBookABTestingService.create(ab_tests, MongoStickyBucketService(application_db)))
    logger.info("A/B testing: running A/B tests %s", list(ab_tests))


async def stop_ab_testing() -> None:
    """Waits for pending assignment writes, then goes back to the no-op service."""
    service = get_ab_testing_service()
    set_ab_testing_service(NoOpABTestingService())
    await service.close()
