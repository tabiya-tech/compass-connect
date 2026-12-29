import asyncio

from fastapi.params import Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.application_state import ApplicationStateManager
from .db_dependencies import CompassDBProvider
from app.conversation_flows.flow_selector import ConversationFlowSelector
from app.store.database_application_state_store import DatabaseApplicationStateStore
from app.users.get_user_preferences_repository import get_user_preferences_repository
from app.users.repositories import IUserPreferenceRepository
from ..app_config import get_application_config

# Lock to ensure that the singleton instance is thread-safe
_application_state_manager_lock = asyncio.Lock()
_application_state_manager_singleton: ApplicationStateManager | None = None


async def get_application_state_manager(
        db: AsyncIOMotorDatabase = Depends(CompassDBProvider.get_application_db),
        user_preferences_repository: IUserPreferenceRepository = Depends(get_user_preferences_repository)
) -> ApplicationStateManager:
    global _application_state_manager_singleton
    if _application_state_manager_singleton is None:  # initial check to avoid the lock if the singleton instance is already created (lock is expensive)
        async with _application_state_manager_lock:  # before modifying the singleton instance, acquire the lock
            if _application_state_manager_singleton is None:  # double check after acquiring the lock
                _app_config = get_application_config()
                _application_state_manager_singleton = ApplicationStateManager(
                    store=DatabaseApplicationStateStore(db),
                    default_country_of_user=_app_config.default_country_of_user,
                    conversation_flow_selector=ConversationFlowSelector(
                        conversation_flow_id=_app_config.conversation_flow_id,
                        ab_tests=_app_config.ab_tests,
                        user_preferences_repository=user_preferences_repository),
                    conversation_flow_region_context_id=_app_config.conversation_flow_region_context_id
                )
    return _application_state_manager_singleton
