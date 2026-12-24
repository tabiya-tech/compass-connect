"""
Stage 6: verify the reply the Interviewer drafted, repair what can be repaired, and offer a fallback.

:func:`verify` only reports what it found: it trims a message that asks too many questions, and flags
an empty or repeated one as a violation. The checks that need to understand the message run after it,
in :mod:`~app.conversation_flows.stages.decision_guardrails`. The retry loop (``guardrails.on_violation``)
lives in the orchestrator, which calls :func:`fallback_message` when a retry fails too.
"""
import difflib
import re

from app.conversation_flows.config.schemas import TITLE_PLACEHOLDER, FlowConfig
from app.conversation_flows.state import (
    GuardrailResult,
    ConversationFlowState,
    NextDirective,
)

REPEAT_SIMILARITY_THRESHOLD = 0.9
"""A draft this similar to a question we already asked counts as a repeat."""

EMPTY_MESSAGE_VIOLATION = "empty_message"
REPEATED_QUESTION_VIOLATION = "repeated_question"

# Found by the decision model (:mod:`~app.conversation_flows.stages.decision_guardrails`), not by :func:`verify`.
PARAPHRASED_REPEAT_VIOLATION = "paraphrased_repeat"
OTHER_LANGUAGE_VIOLATION = "other_language"
SEVERAL_QUESTIONS_VIOLATION = "several_questions"
CLOSE_ASKS_SOMETHING_VIOLATION = "close_asks_something"
TOPIC_SCOPE_CHANGED_VIOLATION = "topic_scope_changed"
CLARIFY_ASKS_MORE_THAN_TYPE_VIOLATION = "clarify_asks_more_than_type"
DEPTH_OFF_TARGET_VIOLATION = "depth_off_target"

_WHITESPACE_PATTERN = re.compile(r"\s+")
_QUESTION_MARK = "?"


def verify(draft: str,
           *,
           directive: NextDirective,
           state: ConversationFlowState,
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

    # The closing text cannot be blank (``ClosingConfig`` rejects it), so this replacement always says something.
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
                     state: ConversationFlowState,
                     flow: FlowConfig) -> str:
    """
    A safe message to send when the Interviewer could not produce an acceptable one.

    Every text comes from the flow. Takes the first fallback for the directive's phase that we have not
    already asked, filling in the target experience's title. Once they have all been used it reuses the
    last one; when the phase has no usable fallbacks it uses the directive's own YAML text, and failing
    that the closing text. A fallback that is blank once filled in (``"{title}"`` with no target
    experience) is never used. The schema keeps the closing text from being blank, so this always
    returns something to say, and a ``CLOSE`` never ends on a new question.
    """
    if directive.action == "CLOSE":
        return flow.closing.text

    title = _target_title(directive, state)
    rendered = [text for candidate in _phase_fallbacks(directive, flow)
                if (text := candidate.replace(TITLE_PLACEHOLDER, title)).strip()]
    if rendered:
        unused = next((text for text in rendered if not _repeats_a_previous_question(text, state)), None)
        if unused is not None:
            return unused
        return rendered[-1]

    if directive.base_text and directive.base_text.strip():
        return directive.base_text
    return flow.closing.text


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


def _repeats_a_previous_question(message: str, state: ConversationFlowState) -> bool:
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
        return flow.depth.fallbacks
    if directive.action == "ASK_BREADTH" and flow.breadth is not None:
        return flow.breadth.fallbacks
    return ()


def _target_title(directive: NextDirective, state: ConversationFlowState) -> str:
    experience_id = directive.target_experience_id or (directive.target.id if directive.target else None)
    experience = state.find_experience(experience_id or "")
    return experience.title if experience is not None else ""
