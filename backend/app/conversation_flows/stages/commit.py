"""
Stage 7: Commit & Respond.

The last stage of a turn writes the message Stage 6 cleared into the session state, so the next turn
knows what was asked, and closes the session when the message was the closing one (``finish_interview``,
spec section 4.2).

Everything here is deterministic and local to the state: persisting the state and sending the message
are the orchestrator's caller's job.
"""
from app.conversation_flows.state import (
    FinishReason,
    GuardrailResult,
    ConversationFlowState,
    NextDirective,
)

QUESTION_MARK = "?"

DEFAULT_CLOSE_REASON: FinishReason = "budget_reached"
"""
Why a session closed when the planner did not say.

The only way to get here is Stage 6's budget override, which closes a turn whose question there is no
budget left to hear the answer to.
"""


def commit(state: ConversationFlowState,
           *,
           directive: NextDirective,
           guardrail_result: GuardrailResult,
           finish_reason: FinishReason | None = None) -> None:
    """
    Write the turn's outcome into ``state``.

    :param state: The session state, updated in place.
    :param directive: The move Stage 4 chose. Kept as the turn's target of record.
    :param guardrail_result: What Stage 6 cleared, which is what the person will read.
    :param finish_reason: Why the interview ends, when Stage 4 decided it does.
    """
    message = guardrail_result.message
    state.turn_tracking.last_assistant_message = message
    if QUESTION_MARK in message:
        state.turn_tracking.previous_questions.append(message)

    if guardrail_result.action == "CLOSE":
        state.turn_tracking.phase = "closing"
        state.turn_tracking.current_target = directive.target if directive.action == "CLOSE" else None
        state.finished = True
        state.finish_reason = finish_reason or DEFAULT_CLOSE_REASON
