"""
Layer B: the Interviewer (Stage 5) writes in the language of the region context's locale, and only in it.

Kenya is bilingual, and the Kenyan region context carries a glossary of Swahili terms, so an adapted
message under ``en-KE`` has drifted into Swahili, most often the opener. These cases run the opener
and a depth question under one locale per language the harness has to support, and a judge checks
the language of what comes back.

The Interviewer runs on the model the deployment runs it on (``DEPLOYED_CONVERSATION_MODEL``), not on
the stronger built-in default of its tier: a fast model with little reasoning is the one that drifts,
so a run on a stronger model would pass while the deployment fails. The judge keeps its deep tier.

    cd backend
    poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_interviewer_language.py
"""
import logging
from dataclasses import dataclass

import pytest

from app.app_config import get_application_config, set_application_config
from app.conversation_flows._test_doubles import with_region_overrides
from app.conversation_flows.config.loader import FlowBundle, load_flow_bundle
from app.conversation_flows.state import (
    CurrentTarget,
    ConversationFlowExperience,
    ConversationFlowState,
    NextDirective,
)
from app.conversation_flows.stages.interviewer import LLMInterviewer
from evaluation_tests.conversation_flows.judges import Judge, language_prompt

logger = logging.getLogger(__name__)

LITE_FLOW_ID = "compass_lite"
REGION_CONTEXT_ID = "kenya_en"
SESSION_ID = 1

DEPLOYED_CONVERSATION_MODEL = "gemini-3.5-flash-lite"
"""The model the deployment sets for LLM_DEFAULT_MODEL and LLM_REASONING_MODEL, the Interviewer's tiers."""

WASHING_CARS = ConversationFlowExperience(experience_id="exp_0",
                                 title="Washing cars at a garage",
                                 experience_type="FORMAL_SECTOR_WAGED_EMPLOYMENT",
                                 responsibilities=["I rinse the cars with a hose"],
                                 reported_under_topic_id="paid_for_someone_else")

A_TRANSCRIPT = [
    ("What work have you done for someone else for pay?", "I wash cars at a garage on Saturdays."),
    ("What did you do to get the cars clean?", "I rinse them with a hose."),
]


@dataclass(frozen=True)
class LocaleCase:
    """A locale the region context can carry, and the language every message under it must be in."""
    locale: str
    region: str
    language: str
    keep_kenyan_framing: bool
    """The Kenyan framing asks for "Kenyan English", so it is kept only where that is the language."""
    keep_kenyan_glossary: bool
    """The Swahili glossary is the pull away from the locale's language, so it is kept for Kenya."""


LOCALE_CASES = [
    LocaleCase(locale="en-KE", region="Kenya", language="English",
               keep_kenyan_framing=True, keep_kenyan_glossary=True),
    LocaleCase(locale="sw-KE", region="Kenya", language="Swahili",
               keep_kenyan_framing=False, keep_kenyan_glossary=True),
    LocaleCase(locale="es-AR", region="Argentina", language="Spanish",
               keep_kenyan_framing=False, keep_kenyan_glossary=False),
    LocaleCase(locale="pt-BR", region="Brazil", language="Portuguese",
               keep_kenyan_framing=False, keep_kenyan_glossary=False),
]

BASE_BUNDLE = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)


@pytest.fixture(name="deployed_conversation_model")
def fixture_deployed_conversation_model(setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """Run the conversation tiers on the deployed model, and put the config back afterwards."""
    original = get_application_config()
    if original.llm_provider != "gemini":
        pytest.skip(f"{DEPLOYED_CONVERSATION_MODEL} is a Gemini model; LLM_PROVIDER is {original.llm_provider}")
    set_application_config(original.model_copy(update={"llm_default_model": DEPLOYED_CONVERSATION_MODEL,
                                                       "llm_reasoning_model": DEPLOYED_CONVERSATION_MODEL}))
    yield
    set_application_config(original)


def _a_bundle(case: LocaleCase) -> FlowBundle:
    """The bundled lite flow, with its region context moved to ``case``'s locale."""
    kenya = BASE_BUNDLE.region_context.config
    return with_region_overrides(BASE_BUNDLE,
                                 locale=case.locale,
                                 language=case.language,
                                 region=case.region,
                                 cultural_framing=kenya.cultural_framing if case.keep_kenyan_framing else None,
                                 glossary=dict(kenya.glossary) if case.keep_kenyan_glossary else {})


def _the_opener(bundle: FlowBundle) -> NextDirective:
    """The opening move of the lite flow, as the planner builds it."""
    flow = bundle.flow.config
    assert flow.opener.ask_mode == "adapted", "a fixed opener is sent verbatim and never translated"
    return NextDirective(action="ASK_TOPIC",
                         ask_mode=flow.opener.ask_mode,
                         target=CurrentTarget(kind="topic", id=flow.topics[0].id),
                         base_text=f"{flow.opener.intro} {flow.topics[0].question}",
                         phase="opener",
                         reason="opener")


def _a_depth_question(bundle: FlowBundle) -> NextDirective:
    """A depth move on the car washing, as the planner builds it."""
    return NextDirective(action="ASK_DEPTH",
                         ask_mode="adapted",
                         target=CurrentTarget(kind="experience", id=WASHING_CARS.experience_id),
                         phase="depth",
                         guidance_override=bundle.flow.config.depth.guidance,
                         reason="depth_new",
                         target_experience_id=WASHING_CARS.experience_id)


def _a_state_partway(bundle: FlowBundle) -> ConversationFlowState:
    """A session two questions in, with the car washing recorded."""
    state = ConversationFlowState.new(SESSION_ID, bundle)
    state.turn_tracking.questions_used = len(A_TRANSCRIPT)
    state.turn_tracking.previous_questions = [question for question, _ in A_TRANSCRIPT]
    state.turn_tracking.last_assistant_message = A_TRANSCRIPT[-1][0]
    state.experiences.append(WASHING_CARS.model_copy(deep=True))
    state.experience_id_counter = 1
    return state


async def _assert_written_in(message: str, *, case: LocaleCase) -> None:
    """Assert, with a judge, that ``message`` is in ``case``'s language and nothing else."""
    assert message.strip(), "the Interviewer's model call failed and returned nothing"
    actual_verdict = await Judge().judge(language_prompt(message, language=case.language), on_failure=True)
    assert actual_verdict.verdict, \
        f"under {case.locale}, '{message}' is not written in {case.language}: {actual_verdict.reasoning}"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
@pytest.mark.parametrize("given_case", LOCALE_CASES, ids=[case.locale for case in LOCALE_CASES])
async def test_the_opener_is_written_in_the_language_of_the_locale(
        given_case: LocaleCase, deployed_conversation_model):  # pylint: disable=unused-argument
    """
    GIVEN the lite flow, whose opener is adapted, under one locale
    WHEN the Interviewer writes the opener
    THEN expect it in the language of that locale, and only in it.
    """
    # GIVEN the Interviewer of the lite flow under the locale, at the start of a session
    given_bundle = _a_bundle(given_case)
    given_interviewer = LLMInterviewer(given_bundle)

    # WHEN it writes the opener
    actual_output, _ = await given_interviewer.compose(state=ConversationFlowState.new(SESSION_ID, given_bundle),
                                                       directive=_the_opener(given_bundle),
                                                       transcript=[])
    logger.info("Under %s the opener was: %s", given_case.locale, actual_output.message)

    # THEN expect it in the language of the locale
    await _assert_written_in(actual_output.message, case=given_case)


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
@pytest.mark.parametrize("given_case", LOCALE_CASES, ids=[case.locale for case in LOCALE_CASES])
async def test_a_question_partway_through_is_written_in_the_language_of_the_locale(
        given_case: LocaleCase, deployed_conversation_model):  # pylint: disable=unused-argument
    """
    GIVEN the lite flow under one locale, two questions into a session held in English
    WHEN the Interviewer writes a depth question
    THEN expect it in the language of the locale, not the language of the transcript.
    """
    # GIVEN the Interviewer of the lite flow under the locale, partway through a session
    given_bundle = _a_bundle(given_case)
    given_interviewer = LLMInterviewer(given_bundle)

    # WHEN it writes a depth question
    actual_output, _ = await given_interviewer.compose(state=_a_state_partway(given_bundle),
                                                       directive=_a_depth_question(given_bundle),
                                                       transcript=A_TRANSCRIPT)
    logger.info("Under %s the depth question was: %s", given_case.locale, actual_output.message)

    # THEN expect it in the language of the locale
    await _assert_written_in(actual_output.message, case=given_case)
