"""Which experience the next depth question is about (spec section 5.3 step 4.6)."""
from app.conversation_flows.config.schemas import DepthConfig, FlowConfig, TopicConfig
from app.conversation_flows.stages.planner.directives import ask_depth
from app.conversation_flows.stages.planner.lookups import active_depth
from app.conversation_flows.state import ConversationFlowExperience, ConversationFlowState, NextDirective


def depth_in_topic(state: ConversationFlowState, topic: TopicConfig, flow: FlowConfig) -> NextDirective | None:
    """A depth question about an experience still being collected that was reported under ``topic``."""
    return _next_depth(state, flow, [exp for exp in state.experiences
                                     if exp.status == "COLLECTING" and exp.reported_under_topic_id == topic.id])


def depth_anywhere(state: ConversationFlowState, flow: FlowConfig) -> NextDirective | None:
    """A depth question about any experience still being collected."""
    return _next_depth(state, flow, [exp for exp in state.experiences if exp.status == "COLLECTING"])


def _next_depth(state: ConversationFlowState,
                flow: FlowConfig,
                candidates: list[ConversationFlowExperience]) -> NextDirective | None:
    """The depth target stays sticky until it is COMPLETE; otherwise pick the first by ``depth.order``."""
    depth = active_depth(flow)
    if depth is None or not candidates:
        return None
    target = state.turn_tracking.current_target
    if target is not None and target.kind == "experience":
        sticky = next((exp for exp in candidates if exp.experience_id == target.id), None)
        if sticky is not None:
            return ask_depth(sticky, depth, reason="depth_sticky")
    return ask_depth(_order_candidates(candidates, depth)[0], depth, reason="depth_new")


def _order_candidates(candidates: list[ConversationFlowExperience], depth: DepthConfig) -> list[ConversationFlowExperience]:
    """Rank depth candidates per ``depth.order``, with the ledger index as the last tiebreaker."""
    ledger_index = {exp.experience_id: index for index, exp in enumerate(candidates)}
    if depth.order == "most_tasks_first":
        return sorted(candidates, key=lambda e: (-len(e.responsibilities), ledger_index[e.experience_id]))
    if depth.order == "priority_types":
        priority_types = depth.priority_types or ()

        def rank(experience: ConversationFlowExperience) -> int:
            return priority_types.index(experience.experience_type) \
                if experience.experience_type in priority_types else len(priority_types)
        return sorted(candidates,
                      key=lambda e: (rank(e), -len(e.responsibilities), ledger_index[e.experience_id]))
    return list(candidates)  # order_found: already in ledger order
