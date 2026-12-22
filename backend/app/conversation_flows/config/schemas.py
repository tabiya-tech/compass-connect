"""
Strict Pydantic models for the three YAML spec kinds the harness reads:

- ``ExperienceTypesConfig`` (``kind: experience_types``): the catalog of experience types.
- ``RegionContextConfig`` (``kind: region_context``): locale, cultural framing and glossary.
- ``FlowConfig`` (``kind: flow``): how the interview is sequenced.

Every model forbids unknown keys and is frozen, so a typo in a spec fails at load time and a
loaded spec cannot be changed while sessions share it. The invariants from the architecture
spec (section 2.4) live in ``model_validator(mode="after")`` on the model that owns them.
Checks that need two specs at once are in ``validation.py``.
"""
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer, model_validator


class FlowSpecError(Exception):
    """Raised when a spec file cannot be found, parsed or validated, or when specs do not fit together."""


SEMVER_PATTERN = r"^\d+\.\d+\.\d+$"
"""Spec versions are SemVer: MAJOR.MINOR.PATCH."""

SPEC_ID_PATTERN = r"^[a-z0-9_]+$"
"""Spec IDs are snake_case. A spec's ID equals its file stem, so this also keeps IDs safe to use in file paths."""

UNKNOWN_EXPERIENCE_TYPE = "UNKNOWN"
"""Reserved by the harness for experiences whose type is not known yet. Specs must not declare it."""

DEFAULT_EXPERIENCE_TYPES_ID = "compass_work_types"
"""The experience types a flow uses when it does not name any."""

TITLE_PLACEHOLDER = "{title}"
"""Placeholder for the experience title in depth fallbacks."""


def _reject_blank(text: str) -> str:
    if not text.strip():
        raise ValueError("must not be blank")
    return text


NonBlankText = Annotated[str, AfterValidator(_reject_blank)]
"""Text the harness may send to the person as is, so it must say something."""

Glossary = Annotated[
    Mapping[str, str],
    AfterValidator(MappingProxyType),
    PlainSerializer(dict, return_type=dict[str, str]),
]
"""A read-only term -> meaning mapping. ``frozen=True`` only stops reassignment, so the glossary of a
cached spec is wrapped as well, to keep its items from being changed. It serializes as a plain dict."""

AskMode = Literal["fixed", "adapted"]
"""``fixed`` sends the YAML text verbatim and skips the Interviewer LLM. ``adapted`` lets the Interviewer phrase it."""

StrategyOrder = Literal["by_topic", "breadth_first", "one_experience_at_a_time"]
TopicPolicy = Literal["skip_if_answered", "adapt_if_partial", "always_ask"]
DepthOrder = Literal["order_found", "priority_types", "most_tasks_first"]
BreadthEndCondition = Literal["all_experiences_have_tasks", "all_experiences_asked", "all_topics_asked", "agent_done"]
LinkSkillsTrigger = Literal["on_experience_complete", "on_interview_end", "never"]
LinkSkillsExecution = Literal["blocking", "background"]
OnViolation = Literal["retry_once_then_fallback", "repair"]
ModelEffort = Literal["low", "medium", "high"]


class _StrictConfig(BaseModel):
    """Base for every config model: unknown keys are rejected and instances are immutable."""
    model_config = ConfigDict(extra="forbid", frozen=True)


# ==============================================================================
# Experience types
# ==============================================================================

class ExperienceTypeConfig(_StrictConfig):
    """One experience type, e.g. ``FORMAL_SECTOR_WAGED_EMPLOYMENT``."""
    id: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ExperienceTypesConfig(_StrictConfig):
    """A catalog of experience types and the rules for telling them apart."""
    kind: Literal["experience_types"]
    schema_version: Literal[1]
    id: str = Field(pattern=SPEC_ID_PATTERN)
    version: str = Field(pattern=SEMVER_PATTERN)
    types: tuple[ExperienceTypeConfig, ...] = Field(min_length=1)
    disambiguation_rules: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check_type_ids(self) -> Self:
        ids = [experience_type.id for experience_type in self.types]
        if UNKNOWN_EXPERIENCE_TYPE in ids:
            raise ValueError(f"'{UNKNOWN_EXPERIENCE_TYPE}' is reserved by the harness and must not be declared in types")
        duplicates = sorted({_id for _id in ids if ids.count(_id) > 1})
        if duplicates:
            raise ValueError(f"types[].id must be unique, found duplicates: {duplicates}")
        return self

    @property
    def type_ids(self) -> tuple[str, ...]:
        """The declared type IDs, in file order."""
        return tuple(experience_type.id for experience_type in self.types)


# ==============================================================================
# Region context
# ==============================================================================

class RegionContextConfig(_StrictConfig):
    """Locale, cultural framing and local glossary injected into the harness prompts."""
    kind: Literal["region_context"]
    schema_version: Literal[1]
    id: str = Field(pattern=SPEC_ID_PATTERN)
    version: str = Field(pattern=SEMVER_PATTERN)
    locale: str = Field(min_length=1)
    """BCP-47 locale, e.g. ``en-KE``."""
    language: str | None = Field(default=None, min_length=1)
    """
    The name in English of the locale's language, e.g. ``English`` for ``en-KE``. The Interviewer is told
    to write in it by name: a fast model reads a bare code next to a bilingual region as that region's
    other language. Without it, the Interviewer is given the language code of ``locale``.
    """
    region: str = Field(min_length=1)
    """Human-readable country or region name."""
    cultural_framing: str | None = None
    glossary: Glossary = Field(default_factory=lambda: MappingProxyType({}))
    """Local term -> meaning."""


# ==============================================================================
# Flow: nested blocks
# ==============================================================================

class OpenerConfig(_StrictConfig):
    """The first assistant message (turn 0). It does not use the question budget."""
    ask_mode: AskMode
    intro: str | None = None
    ask_first_topic: bool = False
    """Append ``topics[0].question`` to the intro. Mutually exclusive with ``question``."""
    question: str | None = None
    """A custom opening question. Mutually exclusive with ``ask_first_topic``."""

    @model_validator(mode="after")
    def _check_exactly_one_question_source(self) -> Self:
        if self.ask_first_topic == (self.question is not None):
            raise ValueError("opener must set exactly one of 'ask_first_topic: true' or 'question'")
        return self


class ClosingConfig(_StrictConfig):
    """The last assistant message. Also the guardrails' fallback for a move that has nothing else to say."""
    ask_mode: AskMode
    text: NonBlankText


class ClarifyUnknownTypeConfig(_StrictConfig):
    """Ask once to resolve an experience whose type is ``UNKNOWN``."""
    enabled: bool = True
    guidance: str | None = None
    """Phrasing guidance for the Interviewer on ``CLARIFY_TYPE``."""


class TopicFollowUpConfig(_StrictConfig):
    """An "anything else?" question asked once per topic before depth. ``{topic_label}`` is filled in."""
    ask_mode: AskMode
    question: str = Field(min_length=1)


class StrategyConfig(_StrictConfig):
    """How the interview is sequenced and how many questions it may ask."""
    order: StrategyOrder
    max_questions: int = Field(gt=0)
    """Maximum assistant questions after the opener before the interview is closed."""
    reserve_questions_after_topics: int | None = Field(default=None, ge=0)
    """Ask pending topics early enough to leave at least this many questions. ``None`` disables it."""
    clarify_unknown_type: ClarifyUnknownTypeConfig | None = None
    topic_follow_up: TopicFollowUpConfig | None = None

    @model_validator(mode="after")
    def _check_reserve_below_budget(self) -> Self:
        if self.reserve_questions_after_topics is not None and self.reserve_questions_after_topics >= self.max_questions:
            raise ValueError(
                f"reserve_questions_after_topics ({self.reserve_questions_after_topics}) "
                f"must be less than max_questions ({self.max_questions})")
        return self


class TopicConfig(_StrictConfig):
    """A topic the interview discovers experiences for, e.g. "paid work for someone else"."""
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    covers: tuple[str, ...] = Field(min_length=1)
    """Experience type IDs that count towards this topic."""
    policy: TopicPolicy
    ask_mode: AskMode
    max_discovery_attempts: int = Field(ge=1)
    question: str = Field(min_length=1)


class BreadthConfig(_StrictConfig):
    """The breadth phase of ``breadth_first`` flows: collect every experience before going deep."""
    enabled: bool = True
    max_questions: int = Field(gt=0)
    tasks_per_experience: int = Field(ge=1)
    ends_early_when: tuple[BreadthEndCondition, ...] = ()
    fallbacks: tuple[NonBlankText, ...] = ()
    """Sent when the Interviewer fails. Tried in order, skipping questions already asked. Required when enabled."""

    @model_validator(mode="after")
    def _check_breadth_invariants(self) -> Self:
        if self.enabled and not self.fallbacks:
            raise ValueError("an enabled breadth block must set at least one fallback")
        return self


class DepthConfig(_StrictConfig):
    """The depth phase: questions about what the person did in one experience."""
    enabled: bool = True
    questions_per_experience: int = Field(ge=1)
    task_target: int | None = Field(default=None, ge=1)
    """Stop early once an experience has this many responsibilities. ``None`` disables it."""
    stop_when_no_new_info: bool = False
    min_questions_before_stop: int = Field(default=0, ge=0)
    max_attempts_without_new_info: int = Field(default=2, ge=1)
    order: DepthOrder = "order_found"
    priority_types: tuple[str, ...] | None = None
    """Required iff ``order == "priority_types"``."""
    guidance: str | None = None
    fallbacks: tuple[NonBlankText, ...] = ()
    """
    Sent when the Interviewer fails. Each must contain ``{title}``. Tried in order, skipping questions
    already asked. Required when enabled.
    """

    @model_validator(mode="after")
    def _check_depth_invariants(self) -> Self:
        if self.min_questions_before_stop > self.questions_per_experience:
            raise ValueError(
                f"min_questions_before_stop ({self.min_questions_before_stop}) "
                f"must not exceed questions_per_experience ({self.questions_per_experience})")
        if (self.order == "priority_types") != bool(self.priority_types):
            raise ValueError("priority_types must be set (non-empty) iff order is 'priority_types'")
        if self.enabled and not self.fallbacks:
            raise ValueError("an enabled depth block must set at least one fallback")
        for fallback in self.fallbacks:
            if TITLE_PLACEHOLDER not in fallback:
                raise ValueError(f"every depth fallback must contain '{TITLE_PLACEHOLDER}', got: {fallback!r}")
        return self


class LinkSkillsConfig(_StrictConfig):
    """When to link skills to experiences."""
    trigger: LinkSkillsTrigger
    surface_to_user: bool
    """``True`` emits a UI event to show the linked skills. ``False`` links silently."""
    execution: LinkSkillsExecution = "blocking"
    """
    ``blocking`` links during the turn, so the reply waits for the skills. ``background`` leaves the
    experiences to the frontend, which links them with a request of its own while the conversation goes on.
    The turn that closes the interview always links whatever is left, whichever this is.
    """


class MilestonesConfig(_StrictConfig):
    """Milestones the planner acts on."""
    link_skills: LinkSkillsConfig


DEFAULT_MAX_QUESTIONS_PER_MESSAGE = 1
DEFAULT_PREVENT_REPEAT_QUESTIONS = True
DEFAULT_ON_VIOLATION: OnViolation = "retry_once_then_fallback"


class GuardrailsConfig(_StrictConfig):
    """Stage 6 checks. Keys left out use the harness defaults."""
    max_questions_per_message: int | None = Field(default=DEFAULT_MAX_QUESTIONS_PER_MESSAGE, ge=1)
    """``None`` means no limit."""
    prevent_repeat_questions: bool = DEFAULT_PREVENT_REPEAT_QUESTIONS
    on_violation: OnViolation = DEFAULT_ON_VIOLATION


DEFAULT_GUARDRAILS = GuardrailsConfig()
"""Guardrails used when a flow has no ``guardrails`` block."""


class GuidanceConfig(_StrictConfig):
    """Flow-specific prompt guidance for the Extractor (Stage 2) and the Interviewer (Stage 5)."""
    audience: str | None = None
    extraction_rules: tuple[str, ...] = ()
    style_rules: tuple[str, ...] = ()
    additional_instructions: str | None = None


class AgentModelConfig(_StrictConfig):
    """Overrides for one LLM agent. Unset fields use the deployment defaults."""
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    effort: ModelEffort | None = None


class ModelsConfig(_StrictConfig):
    """Per-agent model overrides."""
    extractor: AgentModelConfig | None = None
    interviewer: AgentModelConfig | None = None


# ==============================================================================
# Flow
# ==============================================================================

class FlowConfig(_StrictConfig):
    """A complete flow definition: the harness runs a conversation from this and nothing else."""
    kind: Literal["flow"]
    schema_version: Literal[1]
    id: str = Field(pattern=SPEC_ID_PATTERN)
    version: str = Field(pattern=SEMVER_PATTERN)
    experience_types: str = Field(default=DEFAULT_EXPERIENCE_TYPES_ID, pattern=SPEC_ID_PATTERN)
    """ID of the ``ExperienceTypesConfig`` this flow uses."""
    title: str = Field(min_length=1)
    description: str | None = None
    source_ref: str | None = None

    opener: OpenerConfig
    closing: ClosingConfig
    strategy: StrategyConfig
    topics: tuple[TopicConfig, ...] = ()
    breadth: BreadthConfig | None = None
    depth: DepthConfig | None = None
    milestones: MilestonesConfig
    guardrails: GuardrailsConfig | None = None
    guidance: GuidanceConfig = GuidanceConfig()
    models: ModelsConfig | None = None

    @model_validator(mode="after")
    def _check_flow_invariants(self) -> Self:
        if self.opener.ask_first_topic and not self.topics:
            raise ValueError("opener.ask_first_topic requires at least one topic")
        if self.breadth_active != (self.strategy.order == "breadth_first"):
            raise ValueError("breadth must be enabled iff strategy.order is 'breadth_first'")
        topic_ids = self.topic_ids
        duplicates = sorted({_id for _id in topic_ids if topic_ids.count(_id) > 1})
        if duplicates:
            raise ValueError(f"topics[].id must be unique, found duplicates: {duplicates}")
        return self

    @property
    def topic_ids(self) -> tuple[str, ...]:
        """Topic IDs, in the order the flow lists them."""
        return tuple(topic.id for topic in self.topics)

    @property
    def breadth_active(self) -> bool:
        """``True`` when the flow has a breadth phase."""
        return self.breadth is not None and self.breadth.enabled

    @property
    def depth_active(self) -> bool:
        """``True`` when the flow has a depth phase."""
        return self.depth is not None and self.depth.enabled

    @property
    def effective_guardrails(self) -> GuardrailsConfig:
        """The flow's guardrails, or the harness defaults when it has none."""
        return self.guardrails if self.guardrails is not None else DEFAULT_GUARDRAILS
