"""
What the decision model of the Extractor (Stage 2) is sent: the preamble, the context and the questions.

The decision model answers closed-set questions about the same answer the Extractor reads. What each option
means (each intent, each experience type) is sent with its question, so the preamble holds only what no single
option says: how to tell the experience types apart, and the region's local terms. These come from
:mod:`extractor_prompt`, so the two models can never classify an answer by two different sets of rules.

The context is the transcript, the ledger and what the last question asked about, as the Extractor sees them,
followed by the latest answer.
"""
from textwrap import dedent

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE
from app.conversation_flows.state import ConversationFlowState
from app.conversation_flows.stages.prompts import cached_by_bundle, extractor_prompt, ledger, transcript
from common_libs.llm.decision_models import ChoiceQuestion, YesNoQuestion

INTENT_QUESTION_ID = "intent"
RECORDS_WORK_QUESTION_ID = "records_work"

_ROLE = dedent("""\
    # Your role

    You read one answer from a conversation in which a person describes the work they have done, and you
    answer questions about that answer. Judge only the latest answer; the earlier turns are context.""")


@cached_by_bundle
def build_preamble(bundle: FlowBundle) -> str:
    """The session-static text put before every decision call's context, memoized on the bundle's content hashes."""
    types_config = bundle.experience_types.config
    sections = [
        _ROLE,
        "# Telling the experience types apart" if types_config.disambiguation_rules else "",
        extractor_prompt.render_disambiguation_rules(types_config),
        extractor_prompt.render_region(bundle.region_context.config),
    ]
    return "\n\n".join(section for section in sections if section)


def build_context(*,
                  state: ConversationFlowState,
                  conversation: list[tuple[str, str]],
                  user_message: str) -> str:
    """
    What the questions are about: the transcript, the ledger, what the last question asked about, then the answer.

    :param state: The state before this turn is recorded.
    :param conversation: The transcript, including the pair ``user_message`` closes.
    :param user_message: The latest answer.
    """
    blocks = [
        "# Conversation so far",
        transcript.render(conversation),
        "# What has been recorded so far",
        ledger.render(state),
        extractor_prompt.render_current_target(state),
        f"# The latest answer (`{transcript.latest_answer_label(conversation)}`)",
        user_message,
    ]
    return "\n\n".join(block for block in blocks if block)


def gate_questions() -> tuple[ChoiceQuestion, YesNoQuestion]:
    """The questions that decide whether the latest answer needs the generative Extractor at all."""
    return (
        ChoiceQuestion(id=INTENT_QUESTION_ID,
                       question="How does the latest answer relate to the question that was asked?",
                       options=tuple(extractor_prompt.INTENT_DESCRIPTIONS),
                       descriptions=dict(extractor_prompt.INTENT_DESCRIPTIONS)),
        YesNoQuestion(id=RECORDS_WORK_QUESTION_ID,
                      question="Does the latest answer mention any work, task or responsibility, who some work was "
                               "for, where or when it was done, or correct something already recorded, that "
                               "should be recorded?"),
    )


def type_question(*, question_id: str, title: str, bundle: FlowBundle) -> ChoiceQuestion:
    """
    The question that checks the type of one experience.

    :param question_id: Names the question in its batch.
    :param title: How the experience is called, so the model knows which work is meant.
    :param bundle: The pinned specs, whose experience types are the options.

    ``UNKNOWN`` is an option too, for when the answers do not say which type it is. Without it, an answer with
    no cue would still have to put all its probability on the concrete types, and a bias towards one of them
    could carry it over the threshold.
    """
    types = bundle.experience_types.config.types
    descriptions = {experience_type.id: experience_type.description for experience_type in types}
    descriptions[UNKNOWN_EXPERIENCE_TYPE] = "what was said does not settle which of the other types it is."
    return ChoiceQuestion(id=question_id,
                          question=f'Which experience type is the work "{title}"?',
                          options=tuple(descriptions),
                          descriptions=descriptions)
