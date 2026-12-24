"""The :class:`NextDirective` each kind of planner move produces."""
from app.conversation_flows.config.schemas import (
    ClarifyUnknownTypeConfig,
    DepthConfig,
    FlowConfig,
    TopicConfig,
    TopicFollowUpConfig,
)
from app.conversation_flows.stages.planner.reasons import PlannerReason
from app.conversation_flows.state import (
    CurrentTarget,
    ConversationFlowExperience,
    ConversationFlowState,
    NextDirective,
    Phase,
)

TOPIC_LABEL_PLACEHOLDER = "{topic_label}"
"""Filled in with ``topic.label`` when the follow-up question is built."""


def ask_topic(topic: TopicConfig,
              state: ConversationFlowState,
              *,
              reason: PlannerReason,
              phase: Phase = "discovery") -> NextDirective:
    """Ask a topic's question, in the Interviewer's words when the topic is already partly covered and asks for that."""
    partial = state.topic_coverage[topic.id].status == "PARTIAL"
    return NextDirective(
        action="ASK_TOPIC",
        ask_mode="adapted" if (topic.policy == "adapt_if_partial" and partial) else topic.ask_mode,
        target=CurrentTarget(kind="topic", id=topic.id),
        base_text=topic.question,
        phase=phase,
        reason=reason,
    )


def rephrase_topic(topic: TopicConfig, *, reason: PlannerReason = "rephrase") -> NextDirective:
    """Ask the same topic again, in the Interviewer's own words."""
    return NextDirective(
        action="ASK_TOPIC",
        ask_mode="adapted",
        target=CurrentTarget(kind="topic", id=topic.id, is_rephrase=True),
        base_text=topic.question,
        phase="discovery",
        reason=reason,
    )


def ask_topic_follow_up(follow_up: TopicFollowUpConfig, topic: TopicConfig) -> NextDirective:
    """The "anything else?" question for a topic."""
    return NextDirective(
        action="ASK_TOPIC_FOLLOW_UP",
        ask_mode=follow_up.ask_mode,
        target=CurrentTarget(kind="topic_follow_up", id=topic.id),
        base_text=follow_up.question.replace(TOPIC_LABEL_PLACEHOLDER, topic.label),
        phase="discovery",
        reason="topic_follow_up",
    )


def clarify_type(experience: ConversationFlowExperience, clarify: ClarifyUnknownTypeConfig) -> NextDirective:
    """One question to resolve an experience whose type is ``UNKNOWN``."""
    return NextDirective(
        action="CLARIFY_TYPE",
        ask_mode="adapted",
        target=CurrentTarget(kind="unknown_type", id=experience.experience_id),
        phase="discovery",
        guidance_override=clarify.guidance,
        reason="clarify_unknown",
        target_experience_id=experience.experience_id,
    )


def ask_breadth() -> NextDirective:
    """A breadth-phase question: any other work, or more about the work so far."""
    return NextDirective(
        action="ASK_BREADTH",
        ask_mode="adapted",
        target=CurrentTarget(kind="breadth"),
        phase="breadth",
        reason="breadth",
    )


def ask_depth(experience: ConversationFlowExperience, depth: DepthConfig, *, reason: PlannerReason) -> NextDirective:
    """A depth question about one experience."""
    return NextDirective(
        action="ASK_DEPTH",
        ask_mode="adapted",
        target=CurrentTarget(kind="experience", id=experience.experience_id),
        phase="depth",
        guidance_override=depth.guidance,
        reason=reason,
        target_experience_id=experience.experience_id,
    )


def close(flow: FlowConfig, reason: PlannerReason) -> NextDirective:
    """End the interview with the flow's closing text."""
    return NextDirective(
        action="CLOSE",
        ask_mode=flow.closing.ask_mode,
        target=CurrentTarget(kind="closing"),
        base_text=flow.closing.text,
        phase="closing",
        reason=reason,
    )


def join_text(intro: str | None, question: str | None) -> str:
    """The intro and the question as one message, leaving out whichever is missing."""
    return "\n\n".join(part for part in (intro, question) if part)
