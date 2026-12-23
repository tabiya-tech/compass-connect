import sys
import os
import pulumi

# Determine the absolute path to the 'iac' directory
libs_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
# Add this directory to sys.path,
# so that we can import the iac/lib module when we run pulumi from withing the iac/backend directory.
sys.path.insert(0, libs_dir)

from deploy_backend import deploy_backend, BackendServiceConfig
from lib import getconfig, getstackref, getenv, parse_realm_env_name_from_stack, load_dot_realm_env, Version


def main():
    # The environment is the stack name
    _, environment_name, stack_name = parse_realm_env_name_from_stack()

    # Load environment variables
    load_dot_realm_env(stack_name)

    # Get the config values
    location = getconfig("region", "gcp")
    pulumi.info(f'Using location: {location}')
    pulumi.export("location", location)

    cloudrun_max_instance_request_concurrency: int = int(getconfig("max_instance_request_concurrency", "cloudrun"))
    cloudrun_min_instance_count: int = int(getconfig("min_instance_count", "cloudrun"))
    cloudrun_max_instance_count: int = int(getconfig("max_instance_count", "cloudrun"))
    cloudrun_request_timeout: str = str(getconfig("request_timeout", "cloudrun"))
    cloudrun_memory_limit: str = getconfig("memory_limit", "cloudrun")
    cloudrun_cpu_limit: str = str(getconfig("cpu_limit", "cloudrun"))

    api_gateway_timeout: str = str(getconfig("timeout", "api_gateway"))
    api_gateway_rate_limit: str = str(getconfig("rate_limit", "api_gateway"))

    # Get stack references
    env_reference = pulumi.StackReference(f"tabiya-tech/compass-environment/{stack_name}")
    docker_repository = getstackref(env_reference, "docker_repository")
    project = getstackref(env_reference, "project_id")
    project_number = getstackref(env_reference, "project_number")
    environment_type = getstackref(env_reference, "environment_type")

    backend_url = getstackref(env_reference, "backend_url")
    frontend_url = getstackref(env_reference, "frontend_url")
    admin_frontend_url = getstackref(env_reference, "admin_frontend_url")

    # Get backend service configuration
    backend_service_cfg = BackendServiceConfig(
        taxonomy_mongodb_uri=getenv("TAXONOMY_MONGODB_URI", True),
        taxonomy_database_name=getenv("TAXONOMY_DATABASE_NAME"),
        taxonomy_model_id=getenv("TAXONOMY_MODEL_ID"),
        application_mongodb_uri=getenv("APPLICATION_MONGODB_URI", True),
        application_database_name=getenv("APPLICATION_DATABASE_NAME"),
        metrics_mongodb_uri=getenv("METRICS_MONGODB_URI", True),
        metrics_database_name=getenv("METRICS_DATABASE_NAME"),
        userdata_database_name=getenv("USERDATA_DATABASE_NAME"),
        userdata_mongodb_uri=getenv("USERDATA_MONGODB_URI", True),
        career_explorer_mongodb_uri=getenv("CAREER_EXPLORER_MONGODB_URI", True),
        career_explorer_database_name=getenv("CAREER_EXPLORER_DATABASE_NAME"),
        jobs_mongodb_uri=getenv("JOBS_MONGODB_URI", True),
        jobs_database_name=getenv("JOBS_DATABASE_NAME"),
        jobs_collection_name=getenv("JOBS_COLLECTION_NAME"),
        vertex_api_embeddings_region=getenv("VERTEX_API_EMBEDDINGS_REGION", True),
        vertex_api_gen_ai_region=getenv("VERTEX_API_GEN_AI_REGION", True),
        embeddings_service_name=getenv("EMBEDDINGS_SERVICE_NAME"),
        embeddings_model_name=getenv("EMBEDDINGS_MODEL_NAME"),
        target_environment_name=environment_name,
        target_environment_type=environment_type,
        backend_url=backend_url,
        frontend_url=frontend_url,
        admin_frontend_url=admin_frontend_url,
        sentry_dsn=getenv("BACKEND_SENTRY_DSN", True, False),
        sentry_config=getenv("BACKEND_SENTRY_CONFIG", True, False),
        enable_sentry=getenv("BACKEND_ENABLE_SENTRY"),

        # LLM tracing (Langfuse) - all optional, so an environment that has not opted in deploys unchanged.
        enable_tracing=getenv("BACKEND_ENABLE_TRACING", False, False),
        langfuse_host=getenv("BACKEND_LANGFUSE_HOST", False, False),
        langfuse_public_key=getenv("BACKEND_LANGFUSE_PUBLIC_KEY", False, False),
        langfuse_secret_key=getenv("BACKEND_LANGFUSE_SECRET_KEY", True, False),
        tracing_config=getenv("BACKEND_TRACING_CONFIG", False, False),

        # LLM provider and per-tier models - all optional, so an environment that has not opted in deploys unchanged.
        llm_provider=getenv("LLM_PROVIDER", False, False),
        llm_default_model=getenv("LLM_DEFAULT_MODEL", False, False),
        llm_reasoning_model=getenv("LLM_REASONING_MODEL", False, False),
        llm_deep_reasoning_model=getenv("LLM_DEEP_REASONING_MODEL", False, False),
        llm_decision_model=getenv("LLM_DECISION_MODEL", False, False),
        anthropic_api_key=getenv("ANTHROPIC_API_KEY", True, False),

        enable_metrics=getenv("BACKEND_ENABLE_METRICS"),
        default_country_of_user=getenv("DEFAULT_COUNTRY_OF_USER"),
        gcp_oauth_client_id=getenv("GCP_OAUTH_CLIENT_ID"),
        language_config=getenv("BACKEND_LANGUAGE_CONFIG", False, True),

        admin_tenant_id=getenv("ADMIN_FRONTEND_FIREBASE_TENANT_ID", True, True),

        cloudrun_max_instance_request_concurrency=cloudrun_max_instance_request_concurrency,
        cloudrun_min_instance_count=cloudrun_min_instance_count,
        cloudrun_max_instance_count=cloudrun_max_instance_count,
        cloudrun_request_timeout=cloudrun_request_timeout,
        cloudrun_memory_limit=cloudrun_memory_limit,
        cloudrun_cpu_limit=cloudrun_cpu_limit,
        api_gateway_timeout=api_gateway_timeout,
        api_gateway_rate_limit=api_gateway_rate_limit,

        features=getenv("BACKEND_FEATURES", True, False),
        experience_pipeline_config=getenv("BACKEND_EXPERIENCE_PIPELINE_CONFIG", False, False),

        # CV limits (no bucket name env)
        cv_max_uploads_per_user=getenv("BACKEND_CV_MAX_UPLOADS_PER_USER", False, False),
        cv_rate_limit_per_minute=getenv("BACKEND_CV_RATE_LIMIT_PER_MINUTE", False, False),

        skill_explorer_min_questions_before_finishing=getenv("BACKEND_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING",
                                                             False, False),

        # Conversation flow (unset runs the legacy flow)
        conversation_flow_id=getenv("BACKEND_CONVERSATION_FLOW_ID", False, False),
        conversation_flow_region_context_id=getenv("BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID", False, False),

        # Branding
        global_product_name=getenv("GLOBAL_PRODUCT_NAME", False, False),
        enable_cv_upload=getenv("GLOBAL_ENABLE_CV_UPLOAD", False, False),

        # Matching service (optional)
        matching_service_url=getenv("MATCHING_SERVICE_URL", False, False),
        matching_service_api_key=getenv("MATCHING_SERVICE_API_KEY", True, False),

        # Skill linker (optional) and the classifier API it may use
        skill_linker=getenv("BACKEND_SKILL_LINKER", False, False),
        classifier_api_url=getenv("CLASSIFIER_API_URL", False, False),
        classifier_api_key=getenv("CLASSIFIER_API_KEY", True, False),
        classifier_api_version=getenv("CLASSIFIER_API_VERSION", False, False),
        llm_reranker_url=getenv("LLM_RERANKER_URL", False, False),

        # Phase transition behavior (optional)
        inline_phase_transition=getenv("COMPASS_INLINE_PHASE_TRANSITION", False, False),

        # Career Explorer unified config (optional JSON: sectors, country)
        career_explorer_config=getenv("CAREER_EXPLORER_CONFIG", False, False),
        plain_personal_data_fields=getenv("PLAIN_PERSONAL_DATA_FIELDS", False, False),
        extra_allowed_origins=getenv("EXTRA_ALLOWED_ORIGINS", False, False),

        # Channels: the /api/channels/** routes and the chat bots (optional, off by default)
        enable_channels=getenv("BACKEND_ENABLE_CHANNELS", False, False),
        enable_telegram_bot=getenv("BACKEND_ENABLE_TELEGRAM_BOT", False, False),
        telegram_bot_token=getenv("BACKEND_TELEGRAM_BOT_TOKEN", True, False),
        telegram_webhook_secret=getenv("BACKEND_TELEGRAM_WEBHOOK_SECRET", True, False),
        telegram_webhook_url=getenv("BACKEND_TELEGRAM_WEBHOOK_URL", False, False),

        # Voice input and read aloud (optional, off by default)
        speech_to_text_config=getenv("BACKEND_SPEECH_TO_TEXT_CONFIG", False, False),
        text_to_speech_config=getenv("BACKEND_TEXT_TO_SPEECH_CONFIG", False, False),

        # A/B tests (optional, none by default)
        ab_tests=getenv("BACKEND_AB_TESTS", False, False),
    )

    # version of the artifacts to deploy
    deployable_version = Version(
        git_branch_name=getenv("TARGET_GIT_BRANCH_NAME"),
        git_sha=getenv("TARGET_GIT_SHA")
    )

    # Deploy the backend
    deploy_backend(
        project=project,
        location=location,
        project_number=project_number,
        backend_service_cfg=backend_service_cfg,
        docker_repository=docker_repository,
        deployable_version=deployable_version,
    )


if __name__ == "__main__":
    main()
