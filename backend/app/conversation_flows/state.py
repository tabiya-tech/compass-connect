"""
The harness's shared types: the per-session state it persists, and the data each stage hands to the next.

Field names follow the architecture spec (sections 4.1, 4.2, 5.1, 5.3 and 6.2). Unlike the config models,
these are not frozen, because the harness updates them during a turn. They still reject unknown keys, so a
typo in a stage fails loudly instead of being stored. Later PRs import these types and do not change them;
new fields are added with a default so stored sessions keep loading.
"""
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, Union
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import AskMode, FlowConfig
from app.vector_search.esco_entities import SkillEntity
from common_libs.time_utilities import get_now, mongo_date_to_datetime, truncate_microseconds

EXPERIENCE_ID_PREFIX = "exp_"
LINKER_TIMEOUT_SECONDS = 100
"""How long the skill linker may run on one experience in the background before the attempt counts as failed."""
LINKING_LEASE_SECONDS = LINKER_TIMEOUT_SECONDS + 20
"""
How long a background skill-linking claim stays active before another request may retry it. Longer than the linker
may run, so a worker can still save its result or release the lease before another one claims the experience.
The frontend polls for longer than this: see ``MAX_LINK_SKILLS_IN_PROGRESS_POLLS``.
"""
MAX_LINKING_ATTEMPTS = 3
"""
How many times background skill linking is tried on the same inputs of an experience without the user asking for it.
"""

Phase = Literal["opener", "discovery", "breadth", "depth", "closing"]
TargetKind = Literal["topic", "topic_follow_up", "experience", "unknown_type", "breadth", "closing"]
TopicStatus = Literal["NOT_COVERED", "PARTIAL", "COVERED", "EXHAUSTED"]
ExperienceStatus = Literal["COLLECTING", "COMPLETE"]
SkillLinkingStatus = Literal["NOT_READY", "PENDING", "LINKED"]
DepthEndedBy = Literal["task_target", "no_new_info", "questions_per_experience"]
FinishReason = Literal["all_goals_met", "budget_reached", "user_requested_stop", "error"]
DirectiveAction = Literal["ASK_TOPIC", "ASK_TOPIC_FOLLOW_UP", "CLARIFY_TYPE", "ASK_BREADTH", "ASK_DEPTH", "CLOSE"]
TopicCoveredReason = Literal["none_reported", "user_confirmed_complete"]
ExtractionIntent = Literal[
    "PROVIDED_TARGET_INFO",
    "PROVIDED_OTHER_TOPIC_INFO",
    "RULED_OUT_TOPIC",
    "NO_MORE_INFO",
    "ASKED_CLARIFICATION",
    "VAGUE_OR_OFF_TOPIC",
    "USER_REQUESTED_STOP",
]


_STATE_TIMESTAMP_FIELDS = ("created_at", "updated_at")


def _experience_sort_key(experience: dict[str, Any]) -> tuple[int, str]:
    """Order serialized experiences by creation order (``exp_0``, ``exp_1``, ...) despite MongoDB key sorting."""
    exp_id = str(experience.get("experience_id", ""))
    if exp_id.startswith(EXPERIENCE_ID_PREFIX):
        suffix = exp_id[len(EXPERIENCE_ID_PREFIX):]
        if suffix.isdigit():
            return (0, f"{int(suffix):010d}")
    return (1, exp_id)


class _StateModel(BaseModel):
    """Base for every state model: unknown keys are rejected, values stay mutable."""
    model_config = ConfigDict(extra="forbid")


# ==============================================================================
# Session state (spec section 4.1)
# ==============================================================================

class PinnedSpecs(_StateModel):
    """The exact specs a session started with, so a session stays reproducible after the files change."""
    flow_id: str
    flow_version: str
    flow_hash: str
    experience_types_id: str
    experience_types_hash: str
    region_context_id: str
    region_context_hash: str

    @classmethod
    def from_bundle(cls, bundle: FlowBundle) -> "PinnedSpecs":
        """The identities and hashes of every spec in ``bundle``."""
        return cls(
            flow_id=bundle.flow.config.id,
            flow_version=bundle.flow.config.version,
            flow_hash=bundle.flow.hash,
            experience_types_id=bundle.experience_types.config.id,
            experience_types_hash=bundle.experience_types.hash,
            region_context_id=bundle.region_context.config.id,
            region_context_hash=bundle.region_context.hash,
        )


class CurrentTarget(_StateModel):
    """What the last assistant message was asking about."""
    kind: TargetKind
    id: str | None = None
    """A topic ID or experience ID, depending on ``kind``."""
    is_rephrase: bool = False


class TurnTracking(_StateModel):
    """Counters and pointers the planner uses to choose the next move."""
    questions_used: int = 0
    max_questions: int
    phase: Phase = "opener"
    breadth_completed: bool = False
    """Set once the interview has moved on to depth or closing; a breadth phase never reopens after that."""
    interviewer_breadth_done: bool = False
    """
    The Interviewer's latest ``breadth_done`` signal, which the orchestrator copies here. The ``agent_done``
    breadth end condition holds only once this is ``True``.
    """
    active_topic_index: int = 0
    current_target: CurrentTarget | None = None
    attempts_on_current_target: int = 0
    previous_questions: list[str] = Field(default_factory=list)
    consecutive_llm_failures: int = 0
    last_assistant_message: str | None = None

    @property
    def questions_remaining(self) -> int:
        """Questions left in the budget. Never negative."""
        return max(0, self.max_questions - self.questions_used)


class TopicCoverage(_StateModel):
    """How far one topic has been covered."""
    status: TopicStatus = "NOT_COVERED"
    reason: str | None = None
    attempts: int = 0
    follow_up_asked: bool = False
    follow_up_count: int = 0
    follow_up_dry: bool = False
    note: str | None = None


class ConversationFlowExperience(_StateModel):
    """One experience the person told us about."""
    uuid: str = Field(default_factory=lambda: str(uuid4()))
    """Stable ID used to project this experience into the legacy ``ExperienceEntity``."""
    experience_id: str
    """``exp_0``, ``exp_1``, … in creation order. This is the ID the LLM stages see."""
    title: str
    normalized_title: str | None = None
    experience_type: str
    """An experience type ID from the pinned ``ExperienceTypesConfig``, or ``UNKNOWN``."""
    responsibilities: list[str] = Field(default_factory=list)
    questions_and_answers: list[tuple[str, str]] = Field(default_factory=list)
    """(assistant question, user answer) pairs from turns that introduced, clarified or probed this experience."""
    company: str | None = None
    location: str | None = None
    timeline: str | None = None
    reported_under_topic_id: str | None = None
    """The active topic when the experience was reported."""
    depth_questions_asked: int = 0
    attempts_without_new_info: int = 0
    unknown_type_clarified: bool = False
    status: ExperienceStatus = "COLLECTING"
    depth_ended_by: DepthEndedBy | None = None
    skill_linking_status: SkillLinkingStatus = "NOT_READY"
    """Lifecycle of skill linking: ``NOT_READY`` -> ``PENDING`` (set by turn) -> ``LINKED`` (set by linker)."""
    linking_started_at: datetime | None = None
    """UTC timestamp when background skill linking claimed this experience, or ``None`` when idle."""
    linking_input_version: int = 0
    """
    Monotonic revision bumped whenever fields read by the skill linker change on this experience.
    Background skill linking checks this version on claim and commit so a worker running on older
    inputs cannot claim or mark LINKED an experience that a turn updated or merged in place.
    """
    linking_attempts: int = 0
    """
    How many times background skill linking claimed this experience with its current inputs. Counted by the claim
    and not on failure, so an attempt that kills the process counts too. A turn that changes the inputs resets it.
    """
    top_skills: list[SkillEntity] = Field(default_factory=list)
    remaining_skills: list[SkillEntity] = Field(default_factory=list)
    user_edits: dict[str, Any] = Field(default_factory=dict)
    """
    The fields the person changed through ``PATCH /experiences``, as ``ExperienceEntity`` field name -> dumped value.
    Kept apart from the fields above, which hold what the conversation recorded, so that every projection can
    apply the edits again and the original can still be restored. Turns never write it.
    """

    @property
    def skills_linked(self) -> bool:
        """Whether this experience has been linked to taxonomy skills."""
        return self.skill_linking_status == "LINKED"

    def has_active_linking_lease(self, now: datetime, lease_seconds: int = LINKING_LEASE_SECONDS) -> bool:
        """Return whether this experience currently has an unexpired background-linking lease."""
        if self.linking_started_at is None:
            return False
        started_at = self.linking_started_at
        if started_at.tzinfo is None and now.tzinfo is not None:
            started_at = mongo_date_to_datetime(started_at)
        return started_at >= now - timedelta(seconds=lease_seconds)

    def has_exhausted_linking_attempts(self, now: datetime, lease_seconds: int = LINKING_LEASE_SECONDS) -> bool:
        """Return whether every background-linking attempt was used, and the last one is no longer running."""
        return (self.linking_attempts >= MAX_LINKING_ATTEMPTS
                and not self.has_active_linking_lease(now, lease_seconds=lease_seconds))


class ConversationFlowState(_StateModel):
    """Everything the harness persists for one session."""
    session_id: int
    pinned: PinnedSpecs
    turn_tracking: TurnTracking
    topic_coverage: dict[str, TopicCoverage]
    """Topic ID -> coverage. Has one entry per topic of the pinned flow."""
    experiences: list[ConversationFlowExperience] = Field(default_factory=list)
    experience_id_counter: int = 0
    """How many experience IDs were handed out. Not reused when an experience is merged away."""
    finished: bool = False
    finish_reason: FinishReason | None = None
    turn_revision: int = 0
    """
    How many turns were saved. A turn is only saved over the revision it started from, so overlapping turns
    cannot mix their changes. Background skill linking leaves it alone. Documents saved before it existed count as 0.
    """
    created_at: datetime | None = None
    """UTC timestamp when this flow state was created. Never overwritten on updates."""
    updated_at: datetime | None = None
    """UTC timestamp of the last turn or background skill-linking update."""

    @classmethod
    def new(cls, session_id: int, bundle: FlowBundle) -> "ConversationFlowState":
        """A fresh state for a session that starts with ``bundle``."""
        flow = bundle.flow.config
        now = truncate_microseconds(get_now())
        return cls(
            session_id=session_id,
            pinned=PinnedSpecs.from_bundle(bundle),
            turn_tracking=TurnTracking(max_questions=flow.strategy.max_questions),
            topic_coverage={topic_id: TopicCoverage() for topic_id in flow.topic_ids},
            created_at=now,
            updated_at=now,
        )

    @property
    def pending_skill_experiences(self) -> list[ConversationFlowExperience]:
        """Experiences not linked in the background yet, including those that used up their attempts."""
        return [
            exp for exp in self.experiences
            if exp.skill_linking_status == "PENDING"
        ]

    @property
    def pending_skill_experience_ids(self) -> list[str]:
        """IDs of experiences that background skill linking still links without the user asking for it."""
        now = get_now()
        return [exp.experience_id for exp in self.pending_skill_experiences
                if not exp.has_exhausted_linking_attempts(now)]

    @property
    def failed_skill_experience_ids(self) -> list[str]:
        """IDs of experiences that used up their linking attempts, and are only linked when the user asks for it."""
        now = get_now()
        return [exp.experience_id for exp in self.pending_skill_experiences
                if exp.has_exhausted_linking_attempts(now)]

    def experiences_as_document(self) -> dict[str, dict[str, Any]]:
        """Serialize ``experiences`` as a ``uuid``-keyed dict for atomic per-field MongoDB updates."""
        return {exp.uuid: exp.model_dump() for exp in self.experiences}

    @staticmethod
    def needs_document_upgrade(document: dict[str, Any]) -> bool:
        """Return whether a stored document still uses the legacy list-shaped ``experiences`` format."""
        return isinstance(document.get("experiences"), list)

    def document_upgrade_update(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return ``(extra_filter, update_doc)`` to atomically upgrade legacy list-shaped ``experiences``."""
        return (
            {"experiences": {"$type": "array"}},
            {"$set": {"experiences": self.experiences_as_document()}},
        )

    def to_document(self) -> dict[str, Any]:
        """Serialize this state for MongoDB, with ``experiences`` keyed by ``uuid``."""
        document = self.model_dump()
        document["experiences"] = self.experiences_as_document()
        return document

    @classmethod
    def from_document(cls, document: dict[str, Any]) -> "ConversationFlowState":
        """
        Deserialize a MongoDB (or JSON) document into a :class:`ConversationFlowState`.

        Accepts both the current ``uuid``-keyed dict shape for ``experiences`` (restoring creation order
        by ``experience_id``) and the legacy list shape, and ignores unknown top-level or nested fields
        so documents written by older or newer deploys still load cleanly.
        """
        normalized = dict(document)
        raw_experiences = normalized.get("experiences")
        if isinstance(raw_experiences, dict):
            normalized["experiences"] = sorted(raw_experiences.values(), key=_experience_sort_key)
        if isinstance(normalized.get("experiences"), list):
            normalized_experiences = []
            for exp in normalized["experiences"]:
                if isinstance(exp, dict) and isinstance(exp.get("linking_started_at"), datetime):
                    exp = dict(exp)
                    exp["linking_started_at"] = mongo_date_to_datetime(exp["linking_started_at"])
                normalized_experiences.append(exp)
            normalized["experiences"] = normalized_experiences
        for ts_field in _STATE_TIMESTAMP_FIELDS:
            ts_value = normalized.get(ts_field)
            if isinstance(ts_value, datetime):
                normalized[ts_field] = mongo_date_to_datetime(ts_value)
        return cls.model_validate(normalized, extra="ignore")

    def align_topic_coverage(self, flow: FlowConfig) -> None:
        """
        Give ``topic_coverage`` exactly one entry per topic of ``flow``, keeping the coverage already recorded.

        A deploy can change a spec under a running session. A topic added since the session started has
        no entry yet, and the planner would fail on it; it starts as not covered. A topic the spec no
        longer has is dropped, so the ledger stops showing it to the LLM stages.
        """
        self.topic_coverage = {topic_id: self.topic_coverage.get(topic_id) or TopicCoverage()
                               for topic_id in flow.topic_ids}

    def snapshot(self) -> "ConversationFlowState":
        """A deep copy, taken before Stage 3 so Stage 4 can compare before and after."""
        return self.model_copy(deep=True)

    def find_experience(self, experience_id: str) -> ConversationFlowExperience | None:
        """The experience with this ID, or ``None``."""
        return next((exp for exp in self.experiences if exp.experience_id == experience_id), None)


def next_experience_id(state: ConversationFlowState) -> str:
    """
    Hand out the next experience ID (``exp_0``, ``exp_1``, …) and advance the counter.

    Each call returns a new ID, so call it once per experience you create. IDs are never reused,
    even after an experience is merged into another one.
    """
    experience_id = f"{EXPERIENCE_ID_PREFIX}{state.experience_id_counter}"
    state.experience_id_counter += 1
    return experience_id


# ==============================================================================
# Stage 2 -> Stage 3: tool calls and extraction (spec sections 4.2, 6.2)
# ==============================================================================

EXPERIENCE_DETAIL_FIELDS = ("company", "location", "timeline")
"""The fields that say where and when an experience took place. Each is recorded only when the person said it."""

_Company = Annotated[str | None, Field(
    description="Who the work was for or the name of the business, as the person said it. Null when they did not.")]
_Location = Annotated[str | None, Field(
    description="The place where they did the work, as the person said it. Null when they did not.")]
_Timeline = Annotated[str | None, Field(
    description="When they did the work, as the person said it, e.g. '2019 to 2021'. Null when they did not.")]


class AddExperienceCall(_StateModel):
    """Record a new experience. Stage 3 merges it into an existing one when the titles match."""
    tool: Literal["add_experience"] = "add_experience"
    title: str
    experience_type: str
    responsibilities: list[str] = Field(default_factory=list)
    company: _Company = None
    location: _Location = None
    timeline: _Timeline = None


class UpdateExperienceCall(_StateModel):
    """Change an experience's title, type or details, or merge it into another experience."""
    tool: Literal["update_experience"] = "update_experience"
    experience_id: str
    title: str | None = None
    experience_type: str | None = None
    merge_into_id: str | None = None
    company: _Company = None
    location: _Location = None
    timeline: _Timeline = None


class AddResponsibilitiesCall(_StateModel):
    """Add responsibilities to an existing experience."""
    tool: Literal["add_responsibilities"] = "add_responsibilities"
    experience_id: str
    responsibilities: list[str]


class MarkTopicCoveredCall(_StateModel):
    """The person said outright that a topic has nothing (more) to add."""
    tool: Literal["mark_topic_covered"] = "mark_topic_covered"
    topic: str
    reason: TopicCoveredReason
    note: str | None = None


ToolCall = Annotated[
    Union[AddExperienceCall, UpdateExperienceCall, AddResponsibilitiesCall, MarkTopicCoveredCall],
    Field(discriminator="tool"),
]


class ExtractionDecisions(_StateModel):
    """What the Extractor's decision model did on a turn, for the trace."""
    fast_path: bool
    """``True`` when the decision model settled the turn and the generative Extractor was not called."""
    types_left_unknown: list[str] = Field(default_factory=list)
    """The titles or experience IDs whose type the decision model was not confident enough to keep."""


class ExtractionResult(_StateModel):
    """What the Extractor (Stage 2) read from the latest user message."""
    reasoning: str
    """Written first, so classification and dedup are settled before the tool calls."""
    intent: ExtractionIntent
    tool_calls: list[ToolCall] = Field(default_factory=list)
    is_error_turn: bool = False
    """``True`` when the Extractor failed and this is an empty fallback."""
    decisions: ExtractionDecisions | None = None
    """What the decision model did, or ``None`` when the Extractor did not use one."""


class ToolResult(_StateModel):
    """The outcome of one tool call in Stage 3."""
    ok: bool
    tool: str
    error: str | None = None
    experience_id: str | None = None
    """The experience the call created or changed, when there is one."""


class RecordResult(_StateModel):
    """The outcome of every tool call in Stage 3, in call order."""
    tool_results: list[ToolResult] = Field(default_factory=list)


# ==============================================================================
# Stage 4: planning (spec sections 5.1, 5.3)
# ==============================================================================

class TurnDiff(_StateModel):
    """What changed between the state before and after Stage 3."""
    experiences_added: list[str] = Field(default_factory=list)
    experiences_updated: list[str] = Field(default_factory=list)
    tasks_added_by_exp: dict[str, list[str]] = Field(default_factory=dict)
    """Experience ID -> responsibilities added this turn."""
    experiences_merged: dict[str, str] = Field(default_factory=dict)
    """Experience ID merged away this turn -> the experience that now holds it."""
    topics_newly_covered: list[str] = Field(default_factory=list)
    topics_touched_indirectly: list[str] = Field(default_factory=list)
    addressed_current_target: bool = False


class NextDirective(_StateModel):
    """The single move Stage 4 chose, for Stage 5 to phrase."""
    action: DirectiveAction
    ask_mode: AskMode
    target: CurrentTarget | None = None
    base_text: str | None = None
    """Canonical text from the YAML (opener, topic question, follow-up, closing). ``None`` when the move has none."""
    phase: Phase
    guidance_override: str | None = None
    """``depth.guidance`` on ``ASK_DEPTH``, ``strategy.clarify_unknown_type.guidance`` on ``CLARIFY_TYPE``."""
    reason: str
    """Machine-readable trace tag, e.g. ``topic_unasked``, ``reserve_deadline``, ``depth_sticky``."""
    target_experience_id: str | None = None


class PlanResult(_StateModel):
    """Stage 4's output: the next move, which experiences need skills linked, and why the interview ends (if it does)."""
    directive: NextDirective
    experiences_to_link: list[str] = Field(default_factory=list)
    finish_reason: FinishReason | None = None


# ==============================================================================
# Stage 5 and Stage 6 (spec sections 6.3, 7)
# ==============================================================================

class InterviewerOutput(_StateModel):
    """The Interviewer's (Stage 5) phrasing of the directive."""
    reasoning: str = ""
    message: str
    target_experience_id: str | None = None
    """Used only on ``ASK_BREADTH``."""
    breadth_done: bool = False
    """Meant for ``agent_done`` in ``breadth.ends_early_when``. Not read yet: the prompt does not ask for it."""


class GuardrailResult(_StateModel):
    """The message Stage 6 lets through, and what it had to do to get there."""
    message: str
    action: DirectiveAction
    violations: list[str] = Field(default_factory=list)
    used_fallback: bool = False
    repaired: bool = False


# ==============================================================================
# Trace (written in PR 4, read by evaluations in PR 5)
# ==============================================================================

class TurnTrace(_StateModel):
    """One record per turn, for logs, replay and offline scoring. Stage outputs are ``None`` on turns that skip them."""
    extraction: ExtractionResult | None = None
    record: RecordResult | None = None
    diff: TurnDiff | None = None
    directive: NextDirective | None = None
    guardrail: GuardrailResult | None = None
    llm_calls: list[LLMStats] = Field(default_factory=list)
    is_error_turn: bool = False
