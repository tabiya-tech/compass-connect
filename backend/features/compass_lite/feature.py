import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.users.auth import Authentication
from features.compass_lite.config import CompassExperimentConfig
from features.compass_lite.experiment_service import CompassExperimentService, get_compass_experiment_service, \
    set_compass_experiment_service
from features.compass_lite.sticky_bucket_service import MongoStickyBucketService
from features.types import IFeature


class CompassLiteFeature(IFeature):
    """
    POC: the Compass experience experiment, assigned with the GrowthBook SDK (see `experiment_service.py`).
    When disabled or not configured, everyone gets classic.

    BACKEND_FEATURES entry (`config` is `CompassExperimentConfig`):
        "compass_lite": {"feature_name": "Compass experience experiment", "enabled": true,
                         "class_path": "features.compass_lite.feature", "class_name": "CompassLiteFeature",
                         "config": {"unit": "user",
                                    "variants": {"CLASSIC": 0.5, "grid_s3_b_d3": 0.25, "grid_s3_b_d6": 0.25}}}
    """

    def __init__(self) -> None:
        self._logger = logging.getLogger(self.__class__.__name__)

    async def init(self, config: dict[str, Any], application_db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
        experiment_config = CompassExperimentConfig.model_validate(config)
        service = CompassExperimentService(experiment_config, MongoStickyBucketService(application_db))
        await service.start()
        set_compass_experiment_service(service)
        self._logger.info("Compass experience experiment enabled with %s", experiment_config)

    def get_api_router(self, _auth: Authentication) -> None:
        return None

    async def tear_down(self) -> None:
        service = get_compass_experiment_service()
        set_compass_experiment_service(None)
        if service is not None:
            await service.close()
