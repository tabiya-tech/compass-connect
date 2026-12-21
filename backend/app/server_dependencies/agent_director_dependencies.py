import logging

from fastapi import Depends

from app.agent.agent_director.llm_agent_director import LLMAgentDirector
from app.conversation_memory.conversation_memory_manager import ConversationMemoryManager
from app.vector_search.vector_search_dependencies import SearchServices, get_all_search_services
from app.agent.skill_linker.factory import get_skill_linker
from app.agent.skill_linker.linker import ISkillLinker
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.app_config import ApplicationConfig, get_application_config
from app.user_recommendations.services.get_user_recommendations_service import get_user_recommendations_service
from app.user_recommendations.services.service import IUserRecommendationsService
from .conversation_manager_dependencies import get_conversation_memory_manager

logger = logging.getLogger(__name__)


def get_agent_director(conversation_manager: ConversationMemoryManager = Depends(get_conversation_memory_manager),
                       search_services: SearchServices = Depends(get_all_search_services),
                       application_config: ApplicationConfig = Depends(get_application_config),
                       user_recommendations_service: IUserRecommendationsService = Depends(
                           get_user_recommendations_service),
                       ) -> LLMAgentDirector:
    """
    # Get the agent director instance.
    # """

    # We construct a new instance of the agent director every time
    # this is not ideal. However, we can't have a singleton instance since the AgentDirector has state,
    # and when multiple requests are using the same instance, they shouldn't share or mix state.
    # We should eventually refactor the agent director to be stateless, and then we can have a singleton instance.
    experience_pipeline_config = ExperiencePipelineConfig.from_application_config(application_config=application_config,
                                                                                  logger=logger)
    return LLMAgentDirector(
        conversation_manager=conversation_manager,
        search_services=search_services,
        experience_pipeline_config=experience_pipeline_config,
        user_recommendations_service=user_recommendations_service,
        skill_linker=get_skill_linker(application_config=application_config,
                                      search_services=search_services,
                                      experience_pipeline_config=experience_pipeline_config),
    )


def get_configured_skill_linker(search_services: SearchServices = Depends(get_all_search_services),
                                application_config: ApplicationConfig = Depends(get_application_config)
                                ) -> ISkillLinker:
    """The skill linker the deployment is configured with, the same one the agent director gives its agents."""
    experience_pipeline_config = ExperiencePipelineConfig.from_application_config(application_config=application_config,
                                                                                  logger=logger)
    return get_skill_linker(application_config=application_config,
                            search_services=search_services,
                            experience_pipeline_config=experience_pipeline_config)
