"""
Stage 6: verify the reply the Interviewer drafted, repair what can be repaired, and offer a fallback.

:func:`verify` only reports what it found: it trims a message that asks too many questions, and flags
an empty or repeated one as a violation. The retry loop (``guardrails.on_violation``) lives in the
orchestrator, which calls :func:`fallback_message` when a retry fails too.
"""
import difflib
import re

from app.conversation_flows.config.schemas import TITLE_PLACEHOLDER, FlowConfig
from app.conversation_flows.state import (
    GuardrailResult,
    HarnessSessionState,
    NextDirective,
)

REPEAT_SIMILARITY_THRESHOLD = 0.9
"""A draft this similar to a question we already asked counts as a repeat."""

EMPTY_MESSAGE_VIOLATION = "empty_message"
REPEATED_QUESTION_VIOLATION = "repeated_question"

HARNESS_DEFAULT_DEPTH_FALLBACKS: tuple[str, ...] = (
    'Think of one day of this work: "{title}". What did you do, from start to finish?',
    'What is one more thing you did in this work: "{title}"?',
)
"""Used when a flow's ``depth`` block does not set its own fallbacks."""

HARNESS_DEFAULT_BREADTH_FALLBACKS: tuple[str, ...] = (
    "Tell me about a typical day in that work. What did you actually do?",
    "Is there any other work you have done, paid or unpaid, that we have not talked about yet?",
)
"""Used when a flow's ``breadth`` block does not set its own fallbacks."""

_WHITESPACE_PATTERN = re.compile(r"\s+")
_QUESTION_MARK = "?"


def verify(draft: str,
           *,
           directive: NextDirective,
           state: HarnessSessionState,
           flow: FlowConfig) -> GuardrailResult:
    """
    Run the Stage 6 checks, in spec order, over the Interviewer's draft.

    Fixed-mode directives carry text straight from the YAML, so the question-count and repeat checks
    do not apply to them.
    """
    guardrails = flow.effective_guardrails
    message = draft
    violations: list[str] = []
    repaired = False

    if not message.strip():
        return GuardrailResult(
            message=message,
            action=directive.action,
            violations=[EMPTY_MESSAGE_VIOLATION],
        )

    if directive.ask_mode != "fixed":
        message, repaired = _trim_extra_questions(message, guardrails.max_questions_per_message)
        if guardrails.prevent_repeat_questions and _repeats_a_previous_question(message, state):
            violations.append(REPEATED_QUESTION_VIOLATION)

    if state.turn_tracking.questions_remaining == 0 and _QUESTION_MARK in message:
        return GuardrailResult(
            message=flow.closing.text,
            action="CLOSE",
            violations=violations,
            repaired=True,
        )

    return GuardrailResult(message=message, action=directive.action, violations=violations, repaired=repaired)


def fallback_message(*,
                     directive: NextDirective,
                     state: HarnessSessionState,
                     flow: FlowConfig) -> str:
    """
    A safe message to send when the Interviewer could not produce an acceptable one.

    Takes the first fallback for the directive's phase that we have not already asked, filling in the
    target experience's title. Once they have all been used it reuses the last one; when the phase has
    no fallbacks it uses the directive's own YAML text, and failing that the closing text. So this
    always returns something to say.
    """
    if directive.action == "CLOSE":
        return flow.closing.text

    candidates = _phase_fallbacks(directive, flow)
    if candidates:
        title = _target_title(directive, state)
        rendered = [candidate.replace(TITLE_PLACEHOLDER, title) for candidate in candidates]
        unused = next((text for text in rendered if not _repeats_a_previous_question(text, state)), None)
        if unused is not None:
            return unused
        return rendered[-1]

    return directive.base_text or flow.closing.text


# ==============================================================================
# Checks
# ==============================================================================

def _trim_extra_questions(message: str, max_questions: int | None) -> tuple[str, bool]:
    """Cut the message after the Nth question mark. ``None`` means no limit."""
    if max_questions is None or message.count(_QUESTION_MARK) <= max_questions:
        return message, False
    cut_at = -1
    for _ in range(max_questions):
        cut_at = message.index(_QUESTION_MARK, cut_at + 1)
    return message[:cut_at + 1].strip(), True


def _repeats_a_previous_question(message: str, state: HarnessSessionState) -> bool:
    """``True`` when the message is a near-verbatim repeat of something we already asked."""
    normalized = _normalize(message)
    return any(
        difflib.SequenceMatcher(None, normalized, _normalize(previous)).ratio() >= REPEAT_SIMILARITY_THRESHOLD
        for previous in state.turn_tracking.previous_questions
    )


def _normalize(text: str) -> str:
    return _WHITESPACE_PATTERN.sub(" ", text).strip().lower()


# ==============================================================================
# Fallbacks
# ==============================================================================

def _phase_fallbacks(directive: NextDirective, flow: FlowConfig) -> tuple[str, ...]:
    if directive.action == "ASK_DEPTH" and flow.depth is not None:
        return flow.depth.fallbacks or HARNESS_DEFAULT_DEPTH_FALLBACKS
    if directive.action == "ASK_BREADTH" and flow.breadth is not None:
        return flow.breadth.fallbacks or HARNESS_DEFAULT_BREADTH_FALLBACKS
    return ()


def _target_title(directive: NextDirective, state: HarnessSessionState) -> str:
    experience_id = directive.target_experience_id or (directive.target.id if directive.target else None)
    experience = state.find_experience(experience_id or "")
    return experience.title if experience is not None else ""
