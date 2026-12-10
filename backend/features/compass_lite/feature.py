import logging
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.users.auth import Authentication
from features.compass_lite.assignment import CompassExperienceAssigner, CompassLiteConfig, \
    set_compass_experience_assigner
from features.types import IFeature


class CompassLiteFeature(IFeature):
    """
    POC: the Compass Lite A/B test. When enabled, new users are assigned an arm (see `assignment.py`).
    When disabled or not configured, everyone gets the classic experience.

    BACKEND_FEATURES entry:
        "compass_lite": {"feature_name": "Compass Lite A/B test", "enabled": true,
                         "class_path": "features.compass_lite.feature", "class_name": "CompassLiteFeature",
                         "config": {"lite_share": 0.5, "block_size": 4}}
    """

    def __init__(self):
        self._logger = logging.getLogger(self.__class__.__name__)

    async def init(self, config: dict[str, Any], application_db: AsyncIOMotorDatabase):
        compass_lite_config = CompassLiteConfig(**config)
        set_compass_experience_assigner(CompassExperienceAssigner(application_db, compass_lite_config))
        self._logger.info("Compass Lite A/B test enabled with %s", compass_lite_config)

    def get_api_router(self, _auth: Authentication):
        return None

    async def tear_down(self):
        set_compass_experience_assigner(None)
