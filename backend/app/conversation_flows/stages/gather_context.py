"""
Stage 1: Gather Context.

The first stage of a turn reads everything the later stages need and changes nothing: the conversation
so far as a transcript, the message to work from, whether this is the opening turn, and a snapshot of
the state as it was before the turn.

The transcript is built from the **full** history (``ConversationContext.all_history``) and not from the
summarized window, because the two LLM stages are prompted with an append-only numbered transcript
(spec section 6.1): re-summarizing earlier turns would change the prefix of the prompt on every turn and
throw away the provider's prefix cache.
"""
from dataclasses import dataclass

from app.agent.agent_types import AgentInput
from app.conversation_flows.state import ConversationFlowState
from app.conversation_memory.conversation_memory_types import ConversationContext, ConversationTurn

QUESTION_SEPARATOR = "\n\n"
"""Joins the assistant messages of consecutive turns into the one question an answer replies to."""


@dataclass(frozen=True)
class TurnContext:
    """What Stage 1 read. Everything a later stage needs about the turn, and nothing it can write to."""

    transcript: list[tuple[str, str]]
    """The conversation so far as ``(assistant message, user answer)`` pairs, oldest first."""

    user_message: str
    """The message to extract from. Empty on the opening turn."""

    is_opener: bool
    """``True`` when the harness has not said anything yet, so the turn runs ``plan_opener`` instead of Stages 2 and 3."""

    state_before: ConversationFlowState
    """A deep copy of the state as the turn found it. Stage 4 compares it against the recorded state."""


def gather_context(*,
                   state: ConversationFlowState,
                   user_input: AgentInput,
                   context: ConversationContext) -> TurnContext:
    """
    Read the turn's inputs.

    :param state: The session state. It is not changed; only a snapshot of it is taken.
    :param user_input: The message this turn answers.
    :param context: The conversation so far.
    :return: The :class:`TurnContext` the rest of the turn runs on.
    """
    is_opener = _is_opener(state)
    user_message = "" if is_opener else user_input.message
    return TurnContext(
        transcript=build_transcript(context.all_history.turns,
                                    user_message=None if is_opener else user_message),
        user_message=user_message,
        is_opener=is_opener,
        state_before=state.snapshot(),
    )


def build_transcript(turns: list[ConversationTurn], *, user_message: str | None) -> list[tuple[str, str]]:
    """
    Turn the conversation history into ``(assistant message, user answer)`` pairs.

    A history turn holds a user message and the answer to it, so the pairing is shifted by one: each
    pair is the assistant message(s) that *asked* something and the answer that came back. Artificial
    user messages (the director's ``(silence)`` between phases) are not answers, so the assistant
    messages around them are joined into the one question the next real answer replies to.

    :param turns: The conversation history, oldest first.
    :param user_message: The answer that has not been written to the history yet, or ``None`` on a turn
        that has no answer (the opener).
    :return: The pairs, oldest first.
    """
    transcript: list[tuple[str, str]] = []
    question_parts: list[str] = []
    for turn in turns:
        answer = turn.input.message.strip()
        if answer and not turn.input.is_artificial:
            transcript.append((_join(question_parts), answer))
            question_parts = []
        if turn.output.message_for_user:
            question_parts.append(turn.output.message_for_user)
    if user_message is not None:
        transcript.append((_join(question_parts), user_message))
    return transcript


def _is_opener(state: ConversationFlowState) -> bool:
    """
    ``True`` on the session's first harness turn, when the harness has not said anything yet.

    This is read from the state and not from the message. Without ``COMPASS_INLINE_PHASE_TRANSITION`` the
    director wakes the harness with an artificial ``(silence)``, but with it the first turn the harness
    gets is the person's next real message, a reply to the welcome. Either way that turn opens the flow.
    """
    return state.turn_tracking.last_assistant_message is None


def _join(question_parts: list[str]) -> str:
    return QUESTION_SEPARATOR.join(question_parts)
