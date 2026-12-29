from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator

from app.ab_testing.config import ABTestsConfig
from app.agent.skill_linker.classifier import ClassifierApiVersion
from app.agent.skill_linker.config import SkillLinkerType
from app.career_explorer.config import CareerExplorerConfig
from app.channels.config import ChannelsConfig
from app.countries import Country
from app.i18n.language_config import LanguageConfig
from app.speech_to_text.types import SpeechToTextConfig
from app.text_to_speech.types import TextToSpeechConfig
from app.users.cv.constants import DEFAULT_MAX_UPLOADS_PER_USER, DEFAULT_RATE_LIMIT_PER_MINUTE
from app.version.types import Version
from common_libs.observability.config import TracingConfig
from features.types import FeatureSetupConfig

DEFAULT_HANDOFF_LINK_TTL_MINUTES = 24 * 60

DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID = "kenya_en"
"""The region context a conversation flow runs with when the deployment does not name one."""

# The first question (the typical day) is not enough: the model tends to end the exploration after a brief answer to it,
# when the user already shared some details while the experiences were being collected (CORE-903).
DEFAULT_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING = 2

_APPLICATION_NOT_CONFIGURED_ERROR_MESSAGE = "Application configuration is not setup."

LLMProvider = Literal["gemini", "anthropic", "ollama"]


class ApplicationConfig(BaseModel):
    """
    The application configuration.
    This will be used to store the application configuration, instead of using environment variables directly.
    Eventually, it will be used to conditionally load the configuration from environment variables, a file, or
    during testing, from a fixture.
    """

    environment_name: str
    """
    The name of the environment the application is running in.
    """

    version_info: Version
    """
    The version information of the application.
    """

    enable_metrics: bool
    """
    A flag to enable or disable metrics.
    """

    default_country_of_user: Country
    """
    The default country of the user.
    """

    taxonomy_model_id: str
    """
    The taxonomy model id.
    """

    embeddings_service_name: str
    """
    The embeddings service name to use.
    """

    embeddings_model_name: str
    """
    The name of the embeddings model to use.
    """

    features: Optional[dict[str, FeatureSetupConfig]] = {}
    """
    The backend features configuration.
    This is a dictionary that can contain various feature and their configurations.
    """

    experience_pipeline_config: Optional[dict[str, str | int | bool]] = {}
    """
    The configuration for the experience pipeline.
    This is a dictionary that can contain various settings for the pipeline.
    """

    enable_cv_upload: bool = False
    """
    A flag to enable or disable the CV upload feature.
    When disabled, CV upload routes will not be registered and CV indexes will not be created.
    """

    # CV storage and upload limits
    cv_storage_bucket: Optional[str] = ""
    cv_max_uploads_per_user: Optional[int] = Field(default=DEFAULT_MAX_UPLOADS_PER_USER, gt=0)
    cv_rate_limit_per_minute: Optional[int] = Field(default=DEFAULT_RATE_LIMIT_PER_MINUTE, gt=0)

    language_config: LanguageConfig
    """
    The language configuration for the backend, including default locale and available locales with date formats.
    """

    app_name: str
    """
    The name of the application.
    """

    disable_registration_code: bool = False
    """
    A flag to disable registration code validation for registered users.
    """

    matching_service_url: str
    """
    URL for the matching service API endpoint (Epic 3).
    """

    matching_service_api_key: str
    """
    API key for authenticating with the matching service (Epic 3).
    """

    inline_phase_transition: bool = False
    """
    When True, phase transitions skip the artificial (silence) re-invocation loop.
    The next user message will be routed deterministically via sub-phase instead.
    Corresponds to the COMPASS_INLINE_PHASE_TRANSITION environment variable.
    """

    career_explorer_config: CareerExplorerConfig = Field(default_factory=CareerExplorerConfig)
    """
    Unified Career Explorer configuration (sectors, country).
    Loaded from CAREER_EXPLORER_CONFIG JSON env var.
    """

    handoff_link_ttl_minutes: int = Field(default=DEFAULT_HANDOFF_LINK_TTL_MINUTES, gt=0)
    """
    How long a hand-off link from the integration API can be used, in minutes. Links are re-usable until they expire.
    Loaded from the BACKEND_HANDOFF_LINK_TTL_MINUTES environment variable.
    """

    skill_explorer_min_questions_before_finishing: int = Field(
        default=DEFAULT_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING, gt=0)
    """
    The minimum number of questions the skill explorer asks about an experience before it can end the exploration.
    1 lets the exploration end after the first question.
    Loaded from the BACKEND_SKILL_EXPLORER_MIN_QUESTIONS_BEFORE_FINISHING environment variable.
    """

    integration_return_url_origins: list[str] = Field(default_factory=list)
    """
    The origins a return_url of the integration API can point to, e.g. https://partner.example.org.
    Empty: return_url is refused. Loaded from the BACKEND_INTEGRATION_RETURN_URL_ORIGINS environment variable.
    """

    admin_firebase_tenant_id: str
    """
    The Firebase tenant ID for admin user management operations.
    Loaded from the ADMIN_FIREBASE_TENANT_ID environment variable.
    """

    tracing_config: TracingConfig = Field(default_factory=TracingConfig)
    """
    The LLM tracing (Langfuse) configuration. Disabled by default; see
    `common_libs.observability.config.parse_tracing_config` for how it is loaded from the environment.
    """

    llm_provider: LLMProvider = "gemini"
    """
    Which LLM backend to use for all agents.
      - "gemini"     → Vertex AI / Gemini (default; requires GOOGLE_APPLICATION_CREDENTIALS)
      - "anthropic"  → Anthropic Claude API (requires ANTHROPIC_API_KEY)
      - "ollama"     → Local model via ollama (requires ollama running; see OLLAMA_BASE_URL)
    Set via LLM_PROVIDER environment variable.
    """

    llm_default_model: Optional[str] = None
    """
    The model for the default tier (ModelTier.DEFAULT) of the selected provider.
    When unset, each provider uses its own default (gemini: gemini-3.5-flash-lite,
    anthropic: claude-sonnet-4-6, ollama: qwen2.5:7b).
    Set via LLM_DEFAULT_MODEL environment variable.
    """

    llm_reasoning_model: Optional[str] = None
    """
    The model for the reasoning tier (ModelTier.REASONING) of the selected provider.
    When unset, gemini uses gemini-3.8-flash; other providers fall back to llm_default_model.
    Set via LLM_REASONING_MODEL environment variable.
    """

    llm_deep_reasoning_model: Optional[str] = None
    """
    The model for the deep reasoning tier (ModelTier.DEEP_REASONING) of the selected provider.
    When unset, gemini uses gemini-3.1-pro-preview; other providers fall back to llm_reasoning_model, then llm_default_model.
    Set via LLM_DEEP_REASONING_MODEL environment variable.
    """

    llm_decision_model: Optional[str] = None
    """
    The decision model (closed-set questions answered with probabilities) the harness Extractor (Stage 2) uses
    to skip needless generative calls and to check experience types. When unset, gemini-decision-2 is used.
    Set via LLM_DECISION_MODEL environment variable.
    """

    anthropic_api_key: Optional[str] = None
    """
    API key for the Anthropic Claude API. Required when llm_provider is "anthropic".
    Set via ANTHROPIC_API_KEY environment variable. Treated as a secret — never logged.
    """

    ollama_base_url: str = "http://localhost:11434"
    """
    Base URL for the ollama server. Only used when llm_provider is "ollama".
    Set via OLLAMA_BASE_URL environment variable.
    """

    skill_linker: SkillLinkerType = SkillLinkerType.LLM_PIPELINE
    classifier_api_url: Optional[str] = None
    classifier_api_key: Optional[str] = None
    classifier_api_version: ClassifierApiVersion = ClassifierApiVersion.V2
    llm_reranker_url: Optional[str] = None
    """
    URL of the LLM reranker service. When set, the classifier skill linker reranks the classifier's skill
    candidates with it. Only used when skill_linker is "classifier".
    Set via LLM_RERANKER_URL environment variable.
    """

    channels_config: ChannelsConfig = Field(default_factory=ChannelsConfig)
    """
    The channels of this deployment: the /api/channels/** routes and the chat bots. Off by default.
    Loaded from BACKEND_ENABLE_CHANNELS, BACKEND_ENABLE_TELEGRAM_BOT and BACKEND_TELEGRAM_*, see `parse_channels_config`.
    """

    speech_to_text_config: SpeechToTextConfig = Field(default_factory=SpeechToTextConfig)
    """
    Voice input: the /speech-to-text/** routes, Chirp 3 and the locales it is offered in. Off by default.
    Loaded from BACKEND_SPEECH_TO_TEXT_CONFIG, see `parse_speech_to_text_config`.
    """

    text_to_speech_config: TextToSpeechConfig = Field(default_factory=TextToSpeechConfig)
    """
    Read aloud: the /text-to-speech/** routes, Gemini TTS and the voice of each locale it is offered in. Off by default.
    Loaded from BACKEND_TEXT_TO_SPEECH_CONFIG, see `parse_text_to_speech_config`.
    """

    ab_tests: ABTestsConfig = Field(default_factory=dict)
    """
    The A/B tests to run, by key. None by default: everyone gets the fallback arm and GrowthBook is not loaded.
    Loaded from BACKEND_AB_TESTS, see `parse_ab_tests_config` and app/ab_testing/README.md.
    """

    conversation_flow_id: Optional[str] = None
    """
    The id of the conversation flow (`app/conversation_flows/specs/flows/<id>.yaml`) every new session runs,
    e.g. "compass_lite". None, the default, runs the legacy flow: the experience collection, skills exploration,
    preference elicitation and recommendations of `ExploreExperiencesAgentDirector`, unchanged.
    Not used while the `compass_experience` A/B test is enabled: new sessions then run the flow of the user's arm (see
    `ConversationFlowSelector`).
    The flow is pinned per session when the session is created, so changing this does not move running sessions.
    Loaded from the BACKEND_CONVERSATION_FLOW_ID environment variable.
    """

    conversation_flow_region_context_id: str = DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
    """
    The id of the region context (`app/conversation_flows/specs/region_contexts/<id>.yaml`) the conversation flow
    runs with: the locale, cultural framing and glossary of its prompts. Only used when a conversation
    flow runs: when conversation_flow_id is set, or in the `compass_experience` A/B test.
    Loaded from the BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID environment variable.
    """

    @model_validator(mode='after')
    def check_cv_upload_configurations(self) -> "ApplicationConfig":
        if self.enable_cv_upload and not self.cv_storage_bucket:
            raise ValueError("The cv_storage_bucket must be provided when the cv upload feature is enabled.")
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY must be set when LLM_PROVIDER=anthropic.")
        if self.skill_linker == SkillLinkerType.CLASSIFIER and not (self.classifier_api_url and self.classifier_api_key):
            raise ValueError(f"CLASSIFIER_API_URL and CLASSIFIER_API_KEY must be set when BACKEND_SKILL_LINKER={self.skill_linker.value}.")
        return self


_application_config: ApplicationConfig | None = None


def get_application_config() -> ApplicationConfig:
    """
    Get the application configuration.
    Before calling this function, the application configuration must be set using `set_application_config`.
    :return:
    """
    if _application_config is None:
        raise RuntimeError(_APPLICATION_NOT_CONFIGURED_ERROR_MESSAGE)
    return _application_config


def set_application_config(cfg: ApplicationConfig | None) -> None:
    """
    Set the application configuration. This should be called once at the start of the application.
    :param cfg:
    :return:
    """
    global _application_config
    _application_config = cfg
