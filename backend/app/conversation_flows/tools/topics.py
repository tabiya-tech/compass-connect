"""
Topic-recording tool: ``mark_topic_covered``.

The Extractor only emits this when the person explicitly says a topic has nothing to add. The planner
derives ``PARTIAL`` coverage on its own via ``topics[].covers``, so this tool only sets ``COVERED``
and never downgrades a stronger status.
"""
from app.conversation_flows.config.schemas import ExperienceTypesConfig, FlowConfig
from app.conversation_flows.state import (
    ConversationFlowState,
    MarkTopicCoveredCall,
    ToolResult,
)

_ALLOWED_REASONS = frozenset({"none_reported", "user_confirmed_complete"})
"""The two ``reason`` values the Extractor is allowed to emit for this tool."""


def mark_topic_covered(state: ConversationFlowState,
                       call: MarkTopicCoveredCall,
                       *,
                       types: ExperienceTypesConfig,  # noqa: ARG001 — kept for the uniform tool signature
                       flow: FlowConfig) -> ToolResult:
    """Set ``topic_coverage[call.topic].status = "COVERED"``, unless the topic already has a stronger status."""
    del types
    if call.topic not in flow.topic_ids:
        return ToolResult(ok=False, tool=call.tool, error=f"unknown topic {call.topic!r}")
    if call.reason not in _ALLOWED_REASONS:
        return ToolResult(
            ok=False,
            tool=call.tool,
            error=f"unsupported reason {call.reason!r}; must be one of {sorted(_ALLOWED_REASONS)}",
        )
    coverage = state.topic_coverage[call.topic]
    # Never downgrade (COVERED or EXHAUSTED already captures what we need).
    if coverage.status in ("COVERED", "EXHAUSTED"):
        return ToolResult(ok=True, tool=call.tool)
    coverage.status = "COVERED"
    coverage.reason = call.reason
    if call.note is not None:
        coverage.note = call.note
    return ToolResult(ok=True, tool=call.tool)
