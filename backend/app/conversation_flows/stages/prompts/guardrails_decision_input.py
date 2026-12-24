"""
What the decision model of the guardrails (Stage 6) is sent: the preamble, the context and the questions.

Every question asks whether the draft breaks one rule, so ``yes`` always means a violation, and each question's
``id`` is the name of the violation it finds. The rules are the Interviewer's own (see :mod:`interviewer_prompt`):
the language it must write in, not asking a question again, one question per message, and what each move is for.

The context is the move the draft phrases, the questions already asked, what the person has said, and the draft
itself. Only the person's side of the transcript is sent: the language rule lets the draft use a local term the
person used first, and the interviewer's side is already there as the questions asked.
"""
from textwrap import dedent

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import GuardrailsConfig
from app.conversation_flows.protocols import Transcript
from app.conversation_flows.state import DirectiveAction, ConversationFlowState, NextDirective
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages.prompts import cached_by_bundle, extractor_prompt, interviewer_prompt
from app.conversation_flows.stages.prompts import transcript as transcript_prompt
from common_libs.llm.decision_models import YesNoQuestion

_ROLE = dedent("""\
    # Your role

    An interviewer drafted the next message of a conversation in which a person describes their experience.
    Before it is sent, you check the draft against the interviewer's rules. Judge only the draft.""")

_MOVE_RULES: dict[DirectiveAction, tuple[str, str]] = {
    "CLOSE": (guardrails.CLOSE_ASKS_SOMETHING_VIOLATION,
              "The move ends the conversation. Does the draft ask the person anything or invite them to reply, "
              "even without a question mark?"),
    "ASK_TOPIC": (guardrails.TOPIC_SCOPE_CHANGED_VIOLATION,
                  "Does the draft leave out part of what the canonical wording of the move asks about, narrow it, "
                  "or ask about something else?"),
    "CLARIFY_TYPE": (guardrails.CLARIFY_ASKS_MORE_THAN_TYPE_VIOLATION,
                     "Does the draft ask about anything other than what kind of work the experience was?"),
    "ASK_DEPTH": (guardrails.DEPTH_OFF_TARGET_VIOLATION,
                  "Does the draft ask about another experience than the one the move is about, or ask again about "
                  "a task already recorded for it?"),
}
"""The rule a draft of each move must keep, as the violation it finds and the question that finds it."""


@cached_by_bundle
def build_preamble(bundle: FlowBundle) -> str:
    """The session-static text put before every decision call's context, memoized on the bundle's content hashes."""
    region = bundle.region_context.config
    sections = [
        _ROLE,
        f"# Language\n\nEvery message must be written only in {interviewer_prompt.language_of(region)}, with "
        f"{region.locale} spelling. A local term the person used first may be used back.",
        extractor_prompt.render_region(region),
    ]
    return "\n\n".join(sections)


def build_context(*,
                  state: ConversationFlowState,
                  directive: NextDirective,
                  transcript: Transcript,
                  draft: str) -> str:
    """
    What the questions are about: the move, the questions already asked, what the person has said, then the draft.

    :param state: The current state, read for the target experience and the questions already asked.
    :param directive: The move the draft phrases.
    :param transcript: The conversation so far, oldest first. Only the person's side of it is sent.
    :param draft: The message the Interviewer drafted.
    """
    blocks = [
        "# The move",
        _render_move(state, directive),
        _render_previous_questions(state),
        _render_what_the_person_said(transcript),
        "# The draft",
        draft,
    ]
    return "\n\n".join(block for block in blocks if block)


def questions(*,
              state: ConversationFlowState,
              directive: NextDirective,
              guardrails_config: GuardrailsConfig,
              language: str) -> list[YesNoQuestion]:
    """
    The questions to ask about a draft of ``directive``: only those whose rule applies to it.

    :param state: The current state, read for the questions already asked.
    :param directive: The move the draft phrases.
    :param guardrails_config: The flow's guardrails, which turn the repeat and question-count rules on or off.
    :param language: The language every message must be written in.
    """
    asked = [YesNoQuestion(id=guardrails.OTHER_LANGUAGE_VIOLATION,
                           question=f"Is any part of the draft written in a language other than {language}, "
                                    f"apart from a local term the person used first in what they said?")]

    is_rephrase = directive.target is not None and directive.target.is_rephrase
    # A rephrase asks the last question again on purpose, in simpler words.
    if guardrails_config.prevent_repeat_questions and state.turn_tracking.previous_questions and not is_rephrase:
        asked.append(YesNoQuestion(id=guardrails.PARAPHRASED_REPEAT_VIOLATION,
                                   question="Does the draft ask essentially the same thing as one of the questions "
                                            "already asked, even in other words?"))

    if guardrails_config.max_questions_per_message == 1 and directive.action != "CLOSE":
        # The guidance of a move may ask for two things in one question on purpose, such as clarifying a type
        # by asking whether the person was paid and whose business it was.
        beyond_guidance = ", beyond what the guidance for this move asks for" if directive.guidance_override else ""
        asked.append(YesNoQuestion(id=guardrails.SEVERAL_QUESTIONS_VIOLATION,
                                   question=f"Does the draft ask the person for more than one distinct thing, even "
                                            f"within a single question{beyond_guidance}?"))

    move_rule = _MOVE_RULES.get(directive.action)
    if move_rule is not None and (directive.action != "ASK_TOPIC" or directive.base_text):
        violation, question = move_rule
        asked.append(YesNoQuestion(id=violation, question=question))
    return asked


def _render_move(state: ConversationFlowState, directive: NextDirective) -> str:
    lines = [f"- Move: `{directive.action}`. {interviewer_prompt.ACTION_GUIDE[directive.action]}"]
    if directive.base_text:
        lines.append(f"- The canonical wording of this move: {directive.base_text}")
    if directive.guidance_override:
        lines.append(f"- Guidance for this move: {directive.guidance_override}")
    experience = state.find_experience(directive.target_experience_id or "")
    if experience is not None:
        lines.append(f'- This move is about the experience "{experience.title}".')
        if experience.responsibilities:
            lines.append(f"- Already recorded about it: {'; '.join(experience.responsibilities)}")
    return "\n".join(lines)


def _render_previous_questions(state: ConversationFlowState) -> str:
    if not state.turn_tracking.previous_questions:
        return ""
    lines = ["# Questions already asked", ""]
    lines.extend(f"- {question}" for question in state.turn_tracking.previous_questions)
    return "\n".join(lines)


def _render_what_the_person_said(transcript: Transcript) -> str:
    answers = [answer for _, answer in transcript[-transcript_prompt.MAX_TRANSCRIPT_TURNS:] if answer.strip()]
    if not answers:
        return ""
    lines = ["# What the person has said", ""]
    lines.extend(f"- {answer}" for answer in answers)
    return "\n".join(lines)
