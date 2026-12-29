import asyncio
import json
import logging
import os
from typing import cast

from dotenv import load_dotenv

from fastapi import FastAPI, APIRouter, Depends
from fastapi.middleware.cors import CORSMiddleware

from app.admin.registrations import add_admin_registrations_routes
from app.admin.routes import get_admin_routes
from app.channels.bots.registry import build_channel_bots
from app.channels.config import parse_channels_config
from app.channels.routes import add_channels_routes
from app.ab_testing.config import parse_ab_tests_config, AB_TESTS_CONFIG_ENV_VAR
from app.ab_testing.lifecycle import start_ab_testing, stop_ab_testing
from app.ab_testing.routes import add_ab_testing_routes
from app.speech_to_text.config import parse_speech_to_text_config, SPEECH_TO_TEXT_CONFIG_ENV_VAR
from app.speech_to_text.routes import add_speech_to_text_routes
from app.text_to_speech.config import parse_text_to_speech_config, TEXT_TO_SPEECH_CONFIG_ENV_VAR
from app.text_to_speech.routes import add_text_to_speech_routes
from app.conversations.routes import add_conversation_routes
from app.countries import Country, get_country_from_string
from app.invitations import add_user_invitations_routes
from app.jobs import add_jobs_routes
from app.institutions import add_institutions_routes
from app.job_preferences import add_job_preferences_routes
from app.career_path import add_career_path_routes
from app.career_readiness import add_career_readiness_routes
from app.career_explorer.routes import add_career_explorer_routes
from app.career_explorer.config import parse_career_explorer_config
from app.integration.routes import add_integration_routes
from app.metrics.routes.routes import add_metrics_routes
from app.metrics.services.get_metrics_service import get_metrics_service
from app.analytics.routes import add_analytics_routes
from app.teveta.routes import add_teveta_routes
from app.sentry_init import init_sentry, set_sentry_contexts
from app.server_dependencies.db_dependencies import CompassDBProvider
from app.users.auth import Authentication, ApiKeyAuth
from app.gateway.ingress_mode import validate_ingress_config, get_ingress_mode
from app.gateway.rate_limiter import add_rate_limiter
from app.vector_search.occupation_search_routes import add_occupation_search_routes
from app.vector_search.skill_search_routes import add_skill_search_routes
from app.vector_search.validate_taxonomy_model import validate_taxonomy_model
from app.version.version_routes import add_version_routes
from app.i18n.language_config import get_language_config
from app.middleware.correlation_id_middleware import CorrelationIdMiddleware
from app.errors.handlers import register_exception_handlers

from contextlib import asynccontextmanager

from app.users.routes import add_users_routes
from app.users.get_user_preferences_repository import get_user_preferences_repository
from app.conversations.poc import add_poc_routes
from app.app_config import ApplicationConfig, LLMProvider, set_application_config, get_application_config, \
    DEFAULT_HANDOFF_LINK_TTL_MINUTES, DEFAULT_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING, \
    DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
from app.conversation_flows.config.loader import load_flow_bundle
from app.conversation_flows.flow_selector import COMPASS_EXPERIENCE_AB_TEST_KEY, is_compass_experience_enabled, \
    validate_compass_experience_arms
from app.version.utils import load_version_info
from app.agent.config import ModelTier
from app.agent.skill_linker.classifier import ClassifierApiVersion
from app.agent.skill_linker.config import SkillLinkerType
from common_libs.llm.models_utils import resolve_model_name
from common_libs.logging.log_utilities import setup_logging_config
from common_libs.observability.config import TracingConfig, parse_tracing_config
from common_libs.observability.tracing import init_tracing, shutdown_tracing
from features.loader import FeatureLoader
from starlette.datastructures import State
from app.middleware.brotli_request import BrotliRequestMiddleware
from app.users.cv.constants import (
    DEFAULT_MAX_UPLOADS_PER_USER,
    DEFAULT_RATE_LIMIT_PER_MINUTE,
)


def setup_logging():
    # The configuration is loaded (once) when python imports the module.
    # If the LOG_CONFIG_FILE environment variable is not set, then fallback to the production logging configuration
    log_config_file = os.getenv("LOG_CONFIG_FILE", "logging.cfg.yaml")

    # If the absolute path is not set, then use the relative path to this module
    # As we do not know how the module will be run. It may be started from the __main__ module or from the command line
    # or via uvicorn.
    if not os.path.isabs(log_config_file):
        log_config_file = os.path.join(os.path.dirname(__file__), log_config_file)
    setup_logging_config(log_config_file)
    logging.debug("Logging initialized")


def setup_sentry():
    # Sentry should only be initialized if the environment variable BACKEND_ENABLE_SENTRY is set to true
    # This environment will be set to false for local development or the CI/CD pipeline
    # because the sentry initialization breaks the unit tests (specifically the ones that use the fastapi test client)
    if os.getenv("BACKEND_ENABLE_SENTRY") == "True":
        sentry_dsn = os.getenv("BACKEND_SENTRY_DSN")
        target_environment_name = os.getenv("TARGET_ENVIRONMENT_NAME")

        # Optional JSON configuration similar to frontend
        raw_config = os.getenv("BACKEND_SENTRY_CONFIG", "")
        cfg = None
        if raw_config:
            try:
                cfg = json.loads(raw_config)
                logging.info(f"Loaded BACKEND_SENTRY_CONFIG: {cfg}")
            except json.JSONDecodeError as e:
                logging.warning(f"Invalid BACKEND_SENTRY_CONFIG JSON. Using defaults. Error: {e}")

        if sentry_dsn:
            init_sentry(sentry_dsn, target_environment_name, cfg)
        else:
            logging.warning("BACKEND_SENTRY_DSN environment variable is not set. Sentry will not be initialized")
    else:
        logging.warning("BACKEND_ENABLE_SENTRY environment variable is not set to True.  Sentry will not be initialized")


def load_tracing_config(version_info) -> TracingConfig:
    """
    Build the LLM tracing configuration from the environment.

    Tracing is off unless BACKEND_ENABLE_TRACING is explicitly opted in to, so the feature ships dark
    and a deployment that has not been given Langfuse credentials behaves exactly as it did before.
    The opt-in is matched case-insensitively ("True", "true", "1", "yes"), because environment values
    reach the process in whatever casing the deployment tooling happens to use.

    :param version_info: The loaded backend version, reported to Langfuse as the release.
    :return: The resolved tracing configuration.
    """
    enabled = os.getenv("BACKEND_ENABLE_TRACING", "False").strip().lower() in ("true", "1", "yes")
    if not enabled:
        logging.info("BACKEND_ENABLE_TRACING is not set to True. LLM tracing will not be initialized.")

    return parse_tracing_config(
        enabled=enabled,
        public_key=os.getenv("BACKEND_LANGFUSE_PUBLIC_KEY"),
        secret_key=os.getenv("BACKEND_LANGFUSE_SECRET_KEY"),
        host=os.getenv("BACKEND_LANGFUSE_HOST"),
        environment=os.getenv("TARGET_ENVIRONMENT_NAME"),
        release=version_info.to_version_string(),
        raw_config=os.getenv("BACKEND_TRACING_CONFIG", ""),
    )


############################################
# Load the environment variables
############################################
load_dotenv()

# Setup logging
setup_logging()
logger = logging.getLogger(__name__)

# Setup Sentry
setup_sentry()

# Set up the CORS policy.
# Keep the backend, frontend urls and the environment as separate env variables as a failsafe measure,
# as we want to be certain that both the backend, frontend urls are set correctly,
# especially in non-dev or local environments.

if not os.getenv("FRONTEND_URL"):
    raise ValueError("Mandatory FRONTEND_URL env variable is not set! Please set it to the frontend URL as it is "
                     "required to set the CORS policy correctly.")
frontend_url = os.getenv("FRONTEND_URL")
logger.info(f"Frontend URL: {frontend_url}")

if not os.getenv("BACKEND_URL"):
    raise ValueError("Mandatory BACKEND_URL env variable is not set! Please set it to the backend URL as it is "
                     "required to set the CORS policy correctly for the api documentation /docs.")
backend_url = os.getenv("BACKEND_URL")
logger.info(f"Backend URL: {backend_url}")

if not os.getenv("TARGET_ENVIRONMENT_TYPE"):
    raise ValueError("Mandatory TARGET_ENVIRONMENT_TYPE env variable is not set! Please set it to the target environment type as it is "
                     "required to set the CORS policy correctly for allowing local development if it is set to 'local' or 'dev'.")

target_environment_type = os.getenv("TARGET_ENVIRONMENT_TYPE")
logger.info(f"Target environment: {target_environment_type}")

validate_ingress_config()
logger.info(f"Ingress mode: {get_ingress_mode().value}")

if not os.getenv("TARGET_ENVIRONMENT_NAME"):
    raise ValueError("Mandatory TARGET_ENVIRONMENT_NAME env variable is not set! Please set it to the target environment name as it is "
                     "Required by sentry to know on which environment some Sentry Events occurred")

enable_sentry = os.getenv("BACKEND_ENABLE_SENTRY")
if not enable_sentry:
    raise ValueError("Mandatory BACKEND_ENABLE_SENTRY env variable is not set! Please set it to the either True or False")
logger.info(f"BACKEND_ENABLE_SENTRY: {os.getenv('BACKEND_ENABLE_SENTRY')}")

_metrics_enabled_str = os.getenv("BACKEND_ENABLE_METRICS")
if not _metrics_enabled_str:
    raise ValueError("Mandatory BACKEND_ENABLE_METRICS env variable is not set! Please set it to the either True or False")
logger.info(f"BACKEND_ENABLE_METRICS: {_metrics_enabled_str}")

_default_country_of_user_str = os.getenv("DEFAULT_COUNTRY_OF_USER")
logger.info(f"DEFAULT_COUNTRY_OF_USER: {_default_country_of_user_str}")
if not _default_country_of_user_str:
    logger.warning("DEFAULT_COUNTRY_OF_USER environment variable is not set! Defaulting to 'Unspecified'")
    _default_country_of_user_str = Country.UNSPECIFIED.value

# Check mandatory environment variables and raise an early exception if they are not set
if not os.getenv('TAXONOMY_MONGODB_URI'):
    raise ValueError("Mandatory TAXONOMY_MONGODB_URI env variable is not set!")
if not os.getenv("TAXONOMY_DATABASE_NAME"):
    raise ValueError("Mandatory TAXONOMY_DATABASE_NAME environment variable is not set")
if not os.getenv('APPLICATION_MONGODB_URI'):
    raise ValueError("Mandatory APPLICATION_MONGODB_URI env variable is not set!")
if not os.getenv("APPLICATION_DATABASE_NAME"):
    raise ValueError("Mandatory APPLICATION_DATABASE_NAME environment variable is not set")
if not os.getenv('METRICS_MONGODB_URI'):
    raise ValueError("Mandatory METRICS_MONGODB_URI env variable is not set!")
if not os.getenv("METRICS_DATABASE_NAME"):
    raise ValueError("Mandatory METRICS_DATABASE_NAME environment variable is not set")
if not os.getenv('USERDATA_MONGODB_URI'):
    raise ValueError("Mandatory USERDATA_MONGODB_URI env variable is not set!")
if not os.getenv("USERDATA_DATABASE_NAME"):
    raise ValueError("Mandatory USERDATA_DATABASE_NAME environment variable is not set")
if not os.getenv('CAREER_EXPLORER_MONGODB_URI'):
    raise ValueError("Mandatory CAREER_EXPLORER_MONGODB_URI env variable is not set!")
if not os.getenv("CAREER_EXPLORER_DATABASE_NAME"):
    raise ValueError("Mandatory CAREER_EXPLORER_DATABASE_NAME environment variable is not set")
if not os.getenv('JOBS_MONGODB_URI'):
    raise ValueError("Mandatory JOBS_MONGODB_URI env variable is not set!")
if not os.getenv('TAXONOMY_MODEL_ID'):
    raise ValueError("Mandatory TAXONOMY_MODEL_ID env variable is not set!")
if not os.getenv("EMBEDDINGS_SERVICE_NAME"):
    raise ValueError("Mandatory EMBEDDINGS_SERVICE_NAME environment variable is not set")
if not os.getenv("EMBEDDINGS_MODEL_NAME"):
    raise ValueError("Mandatory EMBEDDINGS_MODEL_NAME environment variable is not set")

# Backend features environment variable is optional.
# If it is not provided, it will be set to an empty dictionary.
_backend_features_config = os.getenv("BACKEND_FEATURES", "{}")
backend_features_config = {}
if _backend_features_config:
    try:
        backend_features_config = json.loads(_backend_features_config)
    except json.JSONDecodeError as e:
        logger.warning(f"Falling back to empty backend features configuration due to error: {e}")
else:
    logger.info("No BACKEND_FEATURES environment variable set, using empty configuration.")

# The experience_pipeline_config environment variable is optional.
# If it is not provided, it will be set to an empty dictionary.
_experience_pipeline_config = os.getenv("BACKEND_EXPERIENCE_PIPELINE_CONFIG", "{}")
experience_pipeline_config = {}
if _experience_pipeline_config:
    try:
        experience_pipeline_config = json.loads(_experience_pipeline_config)
        logger.info(f"Loaded experience pipeline configuration: {experience_pipeline_config}")
    except json.JSONDecodeError as e:
        logger.warning(f"Falling back to empty experience pipeline configuration due to error: {e}")
else:
    logger.info("No EXPERIENCE_PIPELINE_CONFIG environment variable set, using empty configuration.")

# Validate and load BACKEND_LANGUAGE_CONFIG environment variable
try:
    language_config = get_language_config()
    logger.info(f"Loaded BACKEND_LANGUAGE_CONFIG with {len(language_config.available_locales)} available locales")
    logger.info(f"Backend default locale: {language_config.default_locale}")
except RuntimeError as e:
    _error_message = f"BACKEND_LANGUAGE_CONFIG environment variable is not set! {e}"
    logger.error(_error_message)
    raise ValueError(_error_message) from e
except ValueError as e:
    _error_message = f"BACKEND_LANGUAGE_CONFIG environment variable is invalid! {e}"
    logger.error(_error_message)
    raise ValueError(_error_message) from e

# Read invitation code bypass settings
_disable_registration_code = os.getenv("GLOBAL_DISABLE_REGISTRATION_CODE", "").lower() == "true"

# set global application configuration
_global_product_name = os.getenv("GLOBAL_PRODUCT_NAME")
if _global_product_name is None:
    logger.warning("GLOBAL_PRODUCT_NAME environment variable is not set! Defaulting to 'Compass'")
    _global_product_name = "Compass"

# CV upload feature flag - defaults to False if not set
_enable_cv_upload_str = os.getenv("GLOBAL_ENABLE_CV_UPLOAD", "false")
_enable_cv_upload = _enable_cv_upload_str.lower() == "true"
logger.info(f"GLOBAL_ENABLE_CV_UPLOAD: {_enable_cv_upload}")

_version_info = load_version_info()

application_config = ApplicationConfig(
    environment_name=os.getenv("TARGET_ENVIRONMENT_NAME"),
    version_info=_version_info,
    enable_metrics=_metrics_enabled_str.lower() == "true",
    default_country_of_user=get_country_from_string(_default_country_of_user_str),
    taxonomy_model_id=os.getenv('TAXONOMY_MODEL_ID'),
    embeddings_service_name=os.getenv("EMBEDDINGS_SERVICE_NAME"),
    embeddings_model_name=os.getenv("EMBEDDINGS_MODEL_NAME"),
    features=backend_features_config,
    experience_pipeline_config=experience_pipeline_config,
    enable_cv_upload=_enable_cv_upload,
    cv_storage_bucket=os.getenv("BACKEND_CV_STORAGE_BUCKET", ""),
    cv_max_uploads_per_user=os.getenv("BACKEND_CV_MAX_UPLOADS_PER_USER") or DEFAULT_MAX_UPLOADS_PER_USER,
    cv_rate_limit_per_minute=os.getenv("BACKEND_CV_RATE_LIMIT_PER_MINUTE") or DEFAULT_RATE_LIMIT_PER_MINUTE,
    language_config=language_config,
    app_name=_global_product_name.strip(),
    disable_registration_code=_disable_registration_code,
    matching_service_url=os.getenv("MATCHING_SERVICE_URL"),
    matching_service_api_key=os.getenv("MATCHING_SERVICE_API_KEY"),
    inline_phase_transition=os.getenv("COMPASS_INLINE_PHASE_TRANSITION", "").lower() in ("1", "true"),
    career_explorer_config=parse_career_explorer_config(os.getenv("CAREER_EXPLORER_CONFIG")),
    handoff_link_ttl_minutes=os.getenv("BACKEND_HANDOFF_LINK_TTL_MINUTES") or DEFAULT_HANDOFF_LINK_TTL_MINUTES,
    skill_explorer_min_questions_before_finishing=os.getenv("BACKEND_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING")
                                                  or DEFAULT_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING,
    integration_return_url_origins=[o.strip() for o in os.getenv("BACKEND_INTEGRATION_RETURN_URL_ORIGINS", "").split(",")
                                    if o.strip()],
    admin_firebase_tenant_id=os.getenv("ADMIN_FIREBASE_TENANT_ID", ""),
    tracing_config=load_tracing_config(_version_info),
    llm_provider=os.getenv("LLM_PROVIDER") or "gemini",
    llm_default_model=os.getenv("LLM_DEFAULT_MODEL") or None,
    llm_reasoning_model=os.getenv("LLM_REASONING_MODEL") or None,
    llm_deep_reasoning_model=os.getenv("LLM_DEEP_REASONING_MODEL") or None,
    llm_decision_model=os.getenv("LLM_DECISION_MODEL") or None,
    anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
    ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    skill_linker=os.getenv("BACKEND_SKILL_LINKER") or SkillLinkerType.LLM_PIPELINE,
    classifier_api_url=os.getenv("CLASSIFIER_API_URL") or None,
    classifier_api_key=os.getenv("CLASSIFIER_API_KEY") or None,
    classifier_api_version=os.getenv("CLASSIFIER_API_VERSION") or ClassifierApiVersion.V2,
    llm_reranker_url=os.getenv("LLM_RERANKER_URL") or None,
    channels_config=parse_channels_config(enable_channels=os.getenv("BACKEND_ENABLE_CHANNELS"),
                                          enable_telegram_bot=os.getenv("BACKEND_ENABLE_TELEGRAM_BOT"),
                                          telegram_bot_token=os.getenv("BACKEND_TELEGRAM_BOT_TOKEN"),
                                          telegram_webhook_secret=os.getenv("BACKEND_TELEGRAM_WEBHOOK_SECRET"),
                                          telegram_webhook_url=os.getenv("BACKEND_TELEGRAM_WEBHOOK_URL"),
                                          backend_url=backend_url),
    speech_to_text_config=parse_speech_to_text_config(os.getenv(SPEECH_TO_TEXT_CONFIG_ENV_VAR)),
    text_to_speech_config=parse_text_to_speech_config(os.getenv(TEXT_TO_SPEECH_CONFIG_ENV_VAR)),
    ab_tests=parse_ab_tests_config(os.getenv(AB_TESTS_CONFIG_ENV_VAR)),
    conversation_flow_id=os.getenv("BACKEND_CONVERSATION_FLOW_ID") or None,
    conversation_flow_region_context_id=os.getenv("BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID")
                                        or DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID,
)

set_application_config(application_config)

if os.getenv("LLM_MODEL_NAME"):
    logger.warning("LLM_MODEL_NAME is no longer supported and is ignored, use LLM_DEFAULT_MODEL instead.")
if application_config.skill_linker == SkillLinkerType.CLASSIFIER:
    logger.info("Skill linker: %s, API version: %s, LLM reranker: %s", application_config.skill_linker.value,
                application_config.classifier_api_version.value,
                "enabled" if application_config.llm_reranker_url else "disabled")
else:
    logger.info("Skill linker: %s", application_config.skill_linker.value)
logger.info("Speech-to-text: %s, locales: %s",
            "enabled" if application_config.speech_to_text_config.enabled else "disabled",
            sorted(locale.value for locale in application_config.speech_to_text_config.enabled_locales))
logger.info("Text-to-speech: %s, locales: %s",
            "enabled" if application_config.text_to_speech_config.enabled else "disabled",
            sorted(locale.value for locale in application_config.text_to_speech_config.enabled_locales))
logger.info("LLM provider: %s, models: %s", application_config.llm_provider,
            {tier.value: resolve_model_name(tier=tier, provider=application_config.llm_provider) for tier in ModelTier})

##################
# Load the conversation flow, if this deployment runs one, so a bad spec fails the startup
# instead of the first conversation. Unset means the legacy flow, which is the default.
# The same for the flows of the compass_experience A/B test. While it is enabled the flow above is not used, but it still
# has to be valid: new conversations run it again as soon as the A/B test is turned off.
#################
if application_config.conversation_flow_id:
    _flow_bundle = load_flow_bundle(application_config.conversation_flow_id,
                                    application_config.conversation_flow_region_context_id)
    logger.info("Conversation flow: %s v%s, experience types: %s, region context: %s",
                _flow_bundle.flow.config.id, _flow_bundle.flow.config.version,
                _flow_bundle.experience_types.config.id, _flow_bundle.region_context.config.id)
else:
    logger.info("Conversation flow: none, running the legacy flow.")

validate_compass_experience_arms(application_config.ab_tests, application_config.conversation_flow_region_context_id)
if is_compass_experience_enabled(application_config.ab_tests):
    logger.info("Conversation flow: the A/B test %r is enabled, new conversations run the flow of the user's arm "
                "instead: %s", COMPASS_EXPERIENCE_AB_TEST_KEY,
                application_config.ab_tests[COMPASS_EXPERIENCE_AB_TEST_KEY].arms)

##################
# Set up LLM tracing, after setting the application config, because the release and the
# environment are taken from it. Flushed on shutdown from the lifespan below.
#################
init_tracing(application_config.tracing_config)

# warning log when registration code bypass is enabled
if _disable_registration_code:
    logger.warning("GLOBAL_DISABLE_REGISTRATION_CODE is enabled - registered users can create preferences without invitation codes.")

##################
# Set Sentry Context, after setting application config.
# because: some contexts depend on the application config variables.
#################
set_sentry_contexts()


############################################
# Initialize Feature Loader
############################################
feature_loader = FeatureLoader(application_config=application_config)


############################################
# Initialize the chat bots (Telegram)
############################################
channel_bots = build_channel_bots(application_config)


############################################
# Initiate the FastAPI app
############################################

# Configure lifespan events for the FastAPI application
# eg: for startup we need to initialize the database connection and create the indexes
@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Startup logic
    logger.info("Starting up...")

    application_db = await CompassDBProvider.get_application_db()
    taxonomy_db = await CompassDBProvider.get_taxonomy_db()
    userdata_db = await CompassDBProvider.get_userdata_db()
    metrics_db = await CompassDBProvider.get_metrics_db()
    career_explorer_db = await CompassDBProvider.get_career_explorer_db()
    jobs_db = await CompassDBProvider.get_jobs_db()

    app_cfg = get_application_config()
    # Initialize the MongoDB databases
    # run the initialization in parallel
    await asyncio.gather(
        CompassDBProvider.initialize_application_mongo_db(application_db, logger),
        CompassDBProvider.initialize_userdata_mongo_db(userdata_db, logger),
        CompassDBProvider.initialize_metrics_mongo_db(metrics_db, logger),
        CompassDBProvider.initialize_career_explorer_mongo_db(career_explorer_db, logger),
        validate_taxonomy_model(taxonomy_db=taxonomy_db,
                                taxonomy_model_id=app_cfg.taxonomy_model_id,
                                embeddings_service_name=app_cfg.embeddings_service_name,
                                embeddings_model_name=app_cfg.embeddings_model_name),
    )

    metrics_service = await get_metrics_service(
        metrics_db, app_cfg, await get_user_preferences_repository(application_db))
    await start_ab_testing(app_cfg.ab_tests, application_db, metrics_service)

    # We are initializing the feature loader here
    # so that plugins will be loaded after the application is initialized.
    await feature_loader.init(application_db)

    # Start the chat bots once the databases are ready: they register their webhooks in the background.
    if channel_bots:
        for channel_bot in channel_bots:
            await channel_bot.start(metrics_service)

    logger.info("Application started successfully.")
    # noinspection PyUnresolvedReferences
    _app.state.startup_complete.set()  # signal startup complete

    yield

    # Let the chat bots finish the turns in progress while the features and the databases are still up.
    for channel_bot in channel_bots:
        try:
            await channel_bot.stop()
        except Exception as e:  # pylint: disable=broad-except
            logger.exception("Failed to stop the %s bot: %s", channel_bot.channel.value, e)

    # Tear down features before shutting down the application
    # this is important to ensure that the features are properly cleaned up
    # and any resources they hold (which may need database connections) are released.
    await feature_loader.tear_down()

    # Store the pending A/B test assignments while the database is still up.
    await stop_ab_testing()

    # Shutdown logic
    logger.info("Shutting down...")

    # close the database connections
    application_db.client.close()
    taxonomy_db.client.close()
    userdata_db.client.close()
    taxonomy_db.client.close()
    metrics_db.client.close()
    career_explorer_db.client.close()
    jobs_db.client.close()

    # Flush any buffered LLM traces. Cloud Run tears containers down aggressively and without this
    # the last conversation's spans are simply lost.
    shutdown_tracing()

    logger.info("Shutting down completed.")
    # noinspection PyUnresolvedReferences
    _app.state.shutdown_complete.set()  # signal shutdown complete


# Retrieve the backend URL from the environment variables
# and set the server URL to the backend URL so that Swagger UI can correctly call the backend paths
app = FastAPI(
    # redirect_slashes is set False to prevent FastAPI from redirecting when a trailing slash is added.
    title=f"{_global_product_name} API",
    version=get_application_config().version_info.to_version_string(),
    description=f"The {_global_product_name} API is used to interact with the {_global_product_name} conversation agent.",
    redirect_slashes=False,
    swagger_ui_parameters={"docExpansion": "none"},
    servers=[
        {
            "url": backend_url or "/",
            "description": "The backend server"
        }],
    lifespan=lifespan
)
app.state = cast(State, app.state)
app.state.startup_complete = asyncio.Event()
app.state.shutdown_complete = asyncio.Event()

# --- Add BrotliRequestMiddleware before other middlewares ---
app.add_middleware(BrotliRequestMiddleware)

# --- Add the rate limiter when there is no API Gateway in front of the backend (INGRESS_MODE=direct) ---
# The middlewares added later wrap it, so a rejected request still gets the correlation id and the CORS headers,
# and it is rejected before its body is decompressed.
add_rate_limiter(app)

# --- Add CorrelationIdMiddleware for request tracing ---
app.add_middleware(CorrelationIdMiddleware)

# --- Register global exception handlers that enrich responses with correlation_id and sentry_event_id ---
register_exception_handlers(app)

############################################
# Setup the CORS policy
############################################

admin_frontend_url = os.getenv("ADMIN_FRONTEND_URL")
logger.info(f"Admin Frontend URL: {admin_frontend_url}")

origins = [
    frontend_url,
    backend_url + "/docs",
]

if admin_frontend_url:
    origins.append(admin_frontend_url)

_extra_allowed_origins = os.getenv("EXTRA_ALLOWED_ORIGINS")
if _extra_allowed_origins:
    import json as _json
    origins.extend(_json.loads(_extra_allowed_origins))

if target_environment_type == "dev" or target_environment_type == "local":
    logger.info(f"Setting CORS to allow all origins for the {target_environment_type} environment.")
    origins.append("*")

origins = list(set(origins))  # remove duplicates
logger.info(f"Allowed origins: {origins}")

# noinspection PyTypeChecker
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
############################################
# Initiate the Authentication Module for the FastAPI app
############################################
auth = Authentication()

############################################
# Add version routes
############################################
add_version_routes(app)

############################################
# Add routes relevant for the conversation
############################################
add_conversation_routes(app, auth)

############################################
# Add routes relevant for the user management
############################################
add_users_routes(app, auth)

############################################
# Add the A/B testing routes (BACKEND_AB_TESTS)
############################################
add_ab_testing_routes(app, auth)

############################################
# Add the user invitations routes
############################################
add_user_invitations_routes(app)

############################################
# Add admin self-service registration routes
############################################
add_admin_registrations_routes(app, auth)

############################################
# Add the jobs routes
############################################
add_jobs_routes(app, auth)

############################################
# Add the institutions routes
############################################
add_institutions_routes(app, auth)

############################################
# Add the job preferences routes
############################################
add_job_preferences_routes(app)

############################################
# Add the career path routes
############################################
add_career_path_routes(app)

############################################
# Add the career readiness routes
############################################
add_career_readiness_routes(app, auth)
add_career_explorer_routes(app, auth)

############################################
# Add routes relevant for esco search
############################################
api_key_auth = ApiKeyAuth()
search_router = APIRouter(dependencies=[Depends(api_key_auth)], tags=["Search"])
add_occupation_search_routes(search_router)
add_skill_search_routes(search_router)
app.include_router(search_router)

############################################
# Add integration routes (users created by other platforms, hand-off links)
############################################
add_integration_routes(app)

############################################
# Add channels routes (chat bots: Telegram, WhatsApp), when the deployment enables them (BACKEND_ENABLE_CHANNELS).
# Off, the routes are not registered, so they are not in the OpenAPI spec the API gateway is built from either.
############################################
if application_config.channels_config.enabled:
    add_channels_routes(app)
    for _channel_bot in channel_bots:
        app.include_router(_channel_bot.router())
logger.info("Channels: %s, bots: %s", "enabled" if application_config.channels_config.enabled else "disabled",
            [channel.value for channel in application_config.channels_config.enabled_bots])

############################################
# Add the voice input routes, when the deployment enables voice input (BACKEND_SPEECH_TO_TEXT_CONFIG).
############################################
add_speech_to_text_routes(app, auth, application_config.speech_to_text_config)

############################################
# Add the read aloud routes, when the deployment enables read aloud (BACKEND_TEXT_TO_SPEECH_CONFIG).
############################################
add_text_to_speech_routes(app, auth, application_config.text_to_speech_config)

############################################
# Add metrics routes
############################################
add_metrics_routes(app)

############################################
# Add analytics dashboard routes
############################################
add_analytics_routes(app, auth)

############################################
# Add TEVETA knowledge hub routes
############################################
add_teveta_routes(app)

############################################
# Add POC chat routes
############################################
add_poc_routes(app, auth)

############################################
# Add admin user management routes
############################################
admin_routes = get_admin_routes(auth)
app.include_router(admin_routes, prefix="/admin", tags=["Admin"])

############################################
# Add other features routes
############################################
features_router = APIRouter(prefix="/features", tags=["Features"])

# add custom features to the feature router
feature_loader.add_routes(features_router, auth)

# inject the feature router into the main app
app.include_router(features_router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8080)  # nosec B104 # this will be run in a container
