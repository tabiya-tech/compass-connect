"""
Stage 3: Record. Dispatches the Extractor's tool calls into the ledger.

This is a thin wrapper over :func:`~app.conversation_flows.tools.executor.execute_tool_calls`
that reads the pinned experience types and flow from the bundle and skips error turns.
"""
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.state import (
    ExtractionResult,
    ConversationFlowState,
    RecordResult,
)
from app.conversation_flows.tools.executor import execute_tool_calls


def record(state: ConversationFlowState, extraction: ExtractionResult, bundle: FlowBundle) -> RecordResult:
    """Apply ``extraction.tool_calls`` to ``state`` in order. No-op on error turns."""
    if extraction.is_error_turn:
        return RecordResult()
    return execute_tool_calls(
        state,
        extraction.tool_calls,
        types=bundle.experience_types.config,
        flow=bundle.flow.config,
    )
