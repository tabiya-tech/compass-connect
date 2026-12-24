"""Small lookups over the pinned flow and the ledger that every planner step shares."""
from app.conversation_flows.config.schemas import DepthConfig, FlowConfig, TopicConfig
from app.conversation_flows.state import DepthEndedBy, ConversationFlowExperience, ConversationFlowState


def active_depth(flow: FlowConfig) -> DepthConfig | None:
    """The flow's depth block, or ``None`` when the flow has no depth phase."""
    return flow.depth if flow.depth_active else None


def topic_by_id(flow: FlowConfig, topic_id: str | None) -> TopicConfig | None:
    """The topic with this ID, or ``None``."""
    return next((topic for topic in flow.topics if topic.id == topic_id), None)


def active_topic(flow: FlowConfig, state: ConversationFlowState) -> TopicConfig | None:
    """The topic the interview is on, or ``None`` once it is past the topic list."""
    index = state.turn_tracking.active_topic_index
    return flow.topics[index] if 0 <= index < len(flow.topics) else None


def topic_ids_by_experience_type(flow: FlowConfig) -> dict[str, list[str]]:
    """Experience type ID -> the topics whose ``covers`` list it."""
    mapping: dict[str, list[str]] = {}
    for topic in flow.topics:
        for experience_type in topic.covers:
            mapping.setdefault(experience_type, []).append(topic.id)
    return mapping


def pending_topics(flow: FlowConfig, state: ConversationFlowState) -> list[TopicConfig]:
    """The topics still worth asking, in flow order, per each topic's ``policy``."""
    pending: list[TopicConfig] = []
    for topic in flow.topics:
        status = state.topic_coverage[topic.id].status
        if status in ("COVERED", "EXHAUSTED"):
            continue
        if status == "PARTIAL" and topic.policy == "skip_if_answered":
            continue
        pending.append(topic)
    return pending


def complete(experience: ConversationFlowExperience, ended_by: DepthEndedBy) -> None:
    """Close out an experience's depth phase."""
    experience.status = "COMPLETE"
    experience.depth_ended_by = ended_by
