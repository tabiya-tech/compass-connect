"""
The numbered transcript both LLM stages put first in their user message (spec section 6.1).

The rendering is append-only: turn N renders exactly as it did on turn N-1, with one more pair at the
end. That is what makes the prefix of the message stable from turn to turn, so a provider can serve it
from its prefix cache, and it is why nothing here reorders, summarizes or re-wraps earlier turns.

Answers are numbered so the Extractor can be told to read only the latest one.
"""
import logging

MAX_TRANSCRIPT_TURNS = 60
"""
A safety ceiling, not a working limit: a flow's question budget is an order of magnitude smaller than
this. It only exists so a session that somehow runs long cannot grow the prompt without bound.
"""

INTERVIEWER_SPEAKER = "Interviewer"
PERSON_SPEAKER = "Person"

TRUNCATION_NOTICE = "[earlier turns of this conversation are not shown]"
"""Rendered in place of the turns that the ceiling cut, so the LLM knows the start is missing."""

EMPTY_TRANSCRIPT = "[no turns yet: this is the first message of the conversation]"

logger = logging.getLogger(__name__)


def render(transcript: list[tuple[str, str]]) -> str:
    """
    Render the conversation so far as numbered turns.

    Each pair becomes an ``Interviewer:`` line and a ``Person (answer N):`` line, oldest first. ``N`` is
    the position of the answer in the whole conversation, so it keeps counting past the ceiling and the
    "latest answer" is always the highest number.

    :param transcript: ``(assistant_message, user_message)`` pairs, oldest first.
    :return: The transcript as text, or :data:`EMPTY_TRANSCRIPT` when there is nothing to render yet.
    """
    if not transcript:
        return EMPTY_TRANSCRIPT

    lines: list[str] = []
    first_rendered = max(0, len(transcript) - MAX_TRANSCRIPT_TURNS)
    if first_rendered > 0:
        logger.warning("The transcript has %d turns, which is over the %d turn ceiling. Cutting the oldest %d.",
                       len(transcript), MAX_TRANSCRIPT_TURNS, first_rendered)
        lines.append(TRUNCATION_NOTICE)

    for index in range(first_rendered, len(transcript)):
        assistant_message, user_message = transcript[index]
        if assistant_message:
            lines.append(f"{INTERVIEWER_SPEAKER}: {assistant_message}")
        lines.append(f"{PERSON_SPEAKER} (answer {index + 1}): {user_message}")

    return "\n".join(lines)


def latest_answer_label(transcript: list[tuple[str, str]]) -> str:
    """
    How the latest answer is labelled in the rendered transcript, e.g. ``Person (answer 3)``.

    The Extractor's user message names it, so "extract only from the latest answer" points at a line
    the model can actually see.
    """
    return f"{PERSON_SPEAKER} (answer {max(len(transcript), 1)})"
