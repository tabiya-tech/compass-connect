"""
Stage 3 tools: deterministic, flow-agnostic functions that record the facts the Extractor (Stage 2)
read into the harness state. Each tool takes ``(state, call, *, types, flow)``, changes ``state`` in
place and returns a :class:`~app.conversation_flows.state.ToolResult`. The executor dispatches a list
of tool calls and wraps each one so a bad call never fails the turn.
"""
