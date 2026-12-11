import logging
from typing import Any

from fastapi import APIRouter
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.users.auth import Authentication
from features.experiments.config import ExperimentsConfig
from features.experiments.growthbook_service import GrowthBookExperimentService
from features.experiments.routes import get_experiments_router
from features.experiments.service import NoOpExperimentService, get_experiment_service, set_experiment_service
from features.experiments.sticky_bucket_service import MongoStickyBucketService
from features.types import IFeature


class ExperimentsFeature(IFeature):
    """
    Runs the A/B experiments defined in its config (see README.md). When the feature is off, or its config is
    invalid, everyone gets the fallback variant of each experiment.
    """

    def __init__(self) -> None:
        self._logger = logging.getLogger(self.__class__.__name__)

    async def init(self, config: dict[str, Any], application_db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
        # an invalid config raises here: the loader marks the feature as failed_to_init and the no-op service stays
        experiments_config = ExperimentsConfig.model_validate(config)
        service = await GrowthBookExperimentService.create(experiments_config,
                                                           MongoStickyBucketService(application_db))
        set_experiment_service(service)
        self._logger.info("Experiments feature initialized with experiments %s",
                          list(experiments_config.experiments))

    def get_api_router(self, auth: Authentication) -> APIRouter:
        return get_experiments_router(auth)

    async def tear_down(self) -> None:
        service = get_experiment_service()
        set_experiment_service(NoOpExperimentService())
        await service.close()
