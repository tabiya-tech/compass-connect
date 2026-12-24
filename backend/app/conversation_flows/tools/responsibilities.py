"""
Responsibility-recording tool: ``add_responsibilities``, and the dedup rule every tool uses when it
writes responsibilities onto an experience.
"""
import re

from app.conversation_flows.config.schemas import ExperienceTypesConfig, FlowConfig
from app.conversation_flows.state import (
    AddResponsibilitiesCall,
    ConversationFlowState,
    ToolResult,
)

_WHITESPACE_PATTERN = re.compile(r"\s+")
_TRAILING_SENTENCE_PUNCTUATION_PATTERN = re.compile(r"[.,;:!?\s]+$")


def responsibility_key(responsibility: str) -> str:
    """
    The string two responsibilities are compared on: case-folded, whitespace collapsed, trailing
    sentence punctuation dropped.

    Punctuation inside the text is kept, so ``"I develop C++ apps"`` and ``"I develop C# apps"`` stay
    two different responsibilities.
    """
    collapsed = _WHITESPACE_PATTERN.sub(" ", responsibility).strip()
    return _TRAILING_SENTENCE_PUNCTUATION_PATTERN.sub("", collapsed).casefold()


def dedupe_responsibilities(existing: list[str], incoming: list[str]) -> list[str]:
    """Return the items from ``incoming`` that are not already in ``existing`` (per :func:`responsibility_key`), keeping their order."""
    seen = {responsibility_key(entry) for entry in existing}
    added: list[str] = []
    for entry in incoming:
        key = responsibility_key(entry)
        if not key or key in seen:
            continue
        seen.add(key)
        added.append(_WHITESPACE_PATTERN.sub(" ", entry).strip())
    return added


def add_responsibilities(state: ConversationFlowState,
                         call: AddResponsibilitiesCall,
                         *,
                         types: ExperienceTypesConfig,  # noqa: ARG001 — kept for the uniform tool signature
                         flow: FlowConfig) -> ToolResult:  # noqa: ARG001 — kept for the uniform tool signature
    """Append new responsibilities to an existing experience, skipping ones it already lists."""
    del types, flow
    experience = state.find_experience(call.experience_id)
    if experience is None:
        return ToolResult(ok=False, tool=call.tool, error=f"unknown experience_id {call.experience_id!r}")
    experience.responsibilities.extend(dedupe_responsibilities(experience.responsibilities, call.responsibilities))
    return ToolResult(ok=True, tool=call.tool, experience_id=experience.experience_id)
