"""
Dispatch the Extractor's tool calls to their handlers and collect the results.

The executor runs the calls in order and wraps each one in a ``try / except`` so a bad call (an invalid
``experience_id``, a wrong ``experience_type`` …) returns ``ok=False`` and never fails the turn (spec §4.2).
"""
from typing import Callable

from app.conversation_flows.config.schemas import ExperienceTypesConfig, FlowConfig
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    ConversationFlowState,
    MarkTopicCoveredCall,
    RecordResult,
    ToolCall,
    ToolResult,
    UpdateExperienceCall,
)
from app.conversation_flows.tools.experiences import add_experience, update_experience
from app.conversation_flows.tools.responsibilities import add_responsibilities
from app.conversation_flows.tools.topics import mark_topic_covered

ToolHandler = Callable[..., ToolResult]
"""Signature: ``(state, call, *, types, flow) -> ToolResult``."""

_HANDLERS: dict[type[ToolCall], ToolHandler] = {
    AddExperienceCall: add_experience,
    UpdateExperienceCall: update_experience,
    AddResponsibilitiesCall: add_responsibilities,
    MarkTopicCoveredCall: mark_topic_covered,
}


def execute_tool_calls(state: ConversationFlowState,
                       calls: list[ToolCall],
                       *,
                       types: ExperienceTypesConfig,
                       flow: FlowConfig) -> RecordResult:
    """Run every call in order. One bad call does not stop the rest."""
    result = RecordResult()
    for call in calls:
        handler = _HANDLERS.get(type(call))
        if handler is None:
            result.tool_results.append(ToolResult(
                ok=False,
                tool=call.tool,
                error=f"no handler for tool call of type {type(call).__name__}",
            ))
            continue
        try:
            result.tool_results.append(handler(state, call, types=types, flow=flow))
        except Exception as exc:  # pylint: disable=broad-except
            # Spec §4.2: one bad tool call must not fail the turn.
            result.tool_results.append(ToolResult(
                ok=False,
                tool=call.tool,
                error=f"{type(exc).__name__}: {exc}",
            ))
    return result
