import asyncio

from fastapi import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.application_state import ApplicationStateManager
from app.conversation_flows.linked_skills_repository import LinkedSkillsRepository
from app.conversations.experience.service import IExperienceService, ExperienceService
from app.metrics.application_state_metrics_recorder.recorder import ApplicationStateMetricsRecorder
from app.metrics.services.get_metrics_service import get_metrics_service
from app.metrics.services.service import IMetricsService
from app.server_dependencies.application_state_dependencies import get_application_state_manager
from app.server_dependencies.db_dependencies import CompassDBProvider

_experience_service_singleton: IExperienceService | None = None
_experience_service_lock = asyncio.Lock()


async def get_experience_service(
        application_state_manager: ApplicationStateManager = Depends(get_application_state_manager),
        metrics_service: IMetricsService = Depends(get_metrics_service),
        application_db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db)) -> IExperienceService:
    global _experience_service_singleton

    # initial check to avoid the lock if the singleton instance is already created (lock is expensive)
    if _experience_service_singleton is None:

        # before modifying the singleton instance, acquire the lock
        async with _experience_service_lock:
            # double check after acquiring the lock
            if _experience_service_singleton is None:
                app_state_recorder = ApplicationStateMetricsRecorder(
                    application_state_manager=application_state_manager,
                    metrics_service=metrics_service
                )
                _experience_service_singleton = ExperienceService(
                    application_state_metrics_recorder=app_state_recorder,
                    metrics_service=metrics_service,
                    linked_skills_repository=LinkedSkillsRepository(application_db),
                )

    return _experience_service_singleton
