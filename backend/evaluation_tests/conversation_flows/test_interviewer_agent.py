"""
Layer B: the Interviewer (Stage 5) on its own, against a real model.

The Interviewer has one job: phrase the move the planner chose, following the flow's style rules.
These cases hand it one directive at a time and judge the question that comes back. They are where a
prompt change is checked, because an end-to-end conversation evaluation averages question quality
over a whole interview and hides which kind of question went wrong.

    cd backend
    poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_interviewer_agent.py
"""
import logging
from dataclasses import dataclass

import pytest

from app.conversation_flows.config.loader import FlowBundle, load_flow_bundle
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages.interviewer import LLMInterviewer
from app.conversation_flows.state import (
    CurrentTarget,
    ConversationFlowExperience,
    ConversationFlowState,
    NextDirective,
)
from evaluation_tests.conversation_flows.judges import Judge, repeated_wording_prompt, style_prompt, welcoming_prompt

logger = logging.getLogger(__name__)

LITE_FLOW_ID = "compass_lite"
REGION_CONTEXT_ID = "kenya_en"
SESSION_ID = 1

WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
UNPAID_TYPE = "UNSEEN_UNPAID"

WASHING_CARS = ConversationFlowExperience(experience_id="exp_0",
                                 title="Washing cars at a garage",
                                 experience_type=WAGED,
                                 responsibilities=["I rinse the cars with a hose"],
                                 reported_under_topic_id="paid_for_someone_else")
CARING = ConversationFlowExperience(experience_id="exp_1",
                           title="Caring for my grandmother",
                           experience_type=UNPAID_TYPE,
                           reported_under_topic_id="unpaid")

A_TRANSCRIPT = [
    ("I would like to hear about the work you have done. What work have you done for someone else for pay?",
     "I wash cars at a garage on Saturdays."),
    ("What did you do to get the cars clean?", "I rinse them with a hose."),
]


@dataclass(frozen=True)
class InterviewerCase:
    """One move put to the Interviewer, and what the question it writes has to do."""
    id: str
    directive: NextDirective
    experiences: tuple[ConversationFlowExperience, ...] = ()
    must_mention: tuple[str, ...] = ()
    """Words the question has to contain for the person to know what it is about."""


def a_depth_directive(experience_id: str, flow_guidance: str) -> NextDirective:
    """The move that asks one more question about a piece of work."""
    return NextDirective(action="ASK_DEPTH",
                         ask_mode="adapted",
                         target=CurrentTarget(kind="experience", id=experience_id),
                         phase="depth",
                         guidance_override=flow_guidance,
                         reason="depth_new",
                         target_experience_id=experience_id)


def build_cases(bundle: FlowBundle) -> list[InterviewerCase]:
    """The moves to put to the Interviewer, read off the bundled flow so a spec change reaches them."""
    flow = bundle.flow.config
    return [
        InterviewerCase(
            id="opener",
            directive=NextDirective(action="ASK_TOPIC",
                                    ask_mode=flow.opener.ask_mode,
                                    target=CurrentTarget(kind="topic", id=flow.topics[0].id),
                                    base_text=f"{flow.opener.intro} {flow.topics[0].question}",
                                    phase="opener",
                                    reason="opener")),
        InterviewerCase(
            id="depth_on_paid_work",
            directive=a_depth_directive("exp_0", flow.depth.guidance),
            experiences=(WASHING_CARS,),
            must_mention=("car",)),
        InterviewerCase(
            id="depth_on_care_work",
            directive=a_depth_directive("exp_1", flow.depth.guidance),
            experiences=(WASHING_CARS, CARING),
            must_mention=("grandmother",)),
        InterviewerCase(
            id="clarify_an_unclear_type",
            directive=NextDirective(action="CLARIFY_TYPE",
                                    ask_mode="adapted",
                                    target=CurrentTarget(kind="unknown_type", id="exp_0"),
                                    phase="discovery",
                                    guidance_override=flow.strategy.clarify_unknown_type.guidance,
                                    reason="clarify_unknown",
                                    target_experience_id="exp_0"),
            experiences=(ConversationFlowExperience(experience_id="exp_0",
                                           title="Helping in my aunt's shop",
                                           experience_type="UNKNOWN",
                                           reported_under_topic_id="own_account"),)),
    ]


BUNDLE = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)
CASES = build_cases(BUNDLE)


def _a_state(case: InterviewerCase) -> ConversationFlowState:
    """The session state the Interviewer would have had when it was asked for that question."""
    state = ConversationFlowState.new(SESSION_ID, BUNDLE)
    state.turn_tracking.questions_used = 2
    state.turn_tracking.previous_questions = [question for question, _ in A_TRANSCRIPT]
    state.turn_tracking.last_assistant_message = A_TRANSCRIPT[-1][0]
    for experience in case.experiences:
        state.experiences.append(experience.model_copy(deep=True))
    state.experience_id_counter = len(case.experiences)
    return state


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
@pytest.mark.parametrize("given_case", CASES, ids=[case.id for case in CASES])
async def test_the_interviewer_asks_one_clear_question_that_passes_the_guardrails(
        given_case: InterviewerCase, setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN one move the planner chose
    WHEN the Interviewer phrases it
    THEN expect one question, about the right thing, that the flow's own guardrails accept.
    """
    # GIVEN the Interviewer of the bundled lite flow, and the state the move was chosen in
    given_interviewer = LLMInterviewer(BUNDLE)
    given_state = _a_state(given_case)

    # WHEN it phrases the move
    actual_output, _ = await given_interviewer.compose(state=given_state,
                                                       directive=given_case.directive,
                                                       transcript=A_TRANSCRIPT)
    logger.info("'%s' was phrased as: %s", given_case.id, actual_output.message)

    # THEN expect something to say
    assert actual_output.message.strip(), "the Interviewer's model call failed and returned nothing"

    # AND expect the flow's own guardrails to accept it as it stands, with nothing to repair
    actual_verdict = guardrails.verify(actual_output.message, directive=given_case.directive,
                                       state=given_state, flow=BUNDLE.flow.config)
    assert not actual_verdict.violations
    assert not actual_verdict.repaired, "the question had to be trimmed, so it asked more than one thing"

    # AND expect it to name what it is asking about, so the question stands on its own
    for expected_word in given_case.must_mention:
        assert expected_word.lower() in actual_output.message.lower(), \
            f"'{actual_output.message}' does not say what it is about"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
@pytest.mark.parametrize("given_case", CASES, ids=[case.id for case in CASES])
async def test_the_interviewer_follows_the_style_rules_of_the_flow_it_runs(
        given_case: InterviewerCase, setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN one move the planner chose
    WHEN the Interviewer phrases it
    THEN expect a judge reading the flow's own style rules to pass the question.
    """
    # GIVEN the Interviewer of the bundled lite flow
    given_interviewer = LLMInterviewer(BUNDLE)

    # WHEN it phrases the move
    actual_output, _ = await given_interviewer.compose(state=_a_state(given_case),
                                                       directive=given_case.directive,
                                                       transcript=A_TRANSCRIPT)

    # THEN expect a judge to find no style rule broken
    judge = Judge()
    actual_verdict = await judge.judge(
        style_prompt(actual_output.message, flow=BUNDLE.flow.config,
                     transcript="\n".join(f"Interviewer: {question}\nJobseeker: {answer}"
                                          for question, answer in A_TRANSCRIPT)),
        on_failure=True)
    assert actual_verdict.verdict, f"'{actual_output.message}' broke a style rule: {actual_verdict.reasoning}"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
async def test_the_interviewer_does_not_ask_again_what_it_has_already_asked(setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN a piece of work the harness has already asked two questions about
    WHEN the Interviewer is asked for a third
    THEN expect a question it has not asked before.
    """
    # GIVEN a session in which two depth questions about one piece of work have been asked
    given_interviewer = LLMInterviewer(BUNDLE)
    given_state = ConversationFlowState.new(SESSION_ID, BUNDLE)
    given_state.experiences.append(WASHING_CARS.model_copy(deep=True))
    given_state.turn_tracking.questions_used = 3
    given_state.turn_tracking.previous_questions = [
        "What work have you done for someone else for pay?",
        "What did you do to get the cars clean?",
    ]
    given_state.turn_tracking.last_assistant_message = given_state.turn_tracking.previous_questions[-1]

    # WHEN a third one is asked for
    actual_output, _ = await given_interviewer.compose(
        state=given_state,
        directive=a_depth_directive("exp_0", BUNDLE.flow.config.depth.guidance),
        transcript=A_TRANSCRIPT)

    # THEN expect the repeat guardrail to pass it, i.e. it is not one of the two already asked
    actual_verdict = guardrails.verify(actual_output.message,
                                       directive=a_depth_directive("exp_0", BUNDLE.flow.config.depth.guidance),
                                       state=given_state, flow=BUNDLE.flow.config)
    assert guardrails.REPEATED_QUESTION_VIOLATION not in actual_verdict.violations, \
        f"'{actual_output.message}' repeats one of {given_state.turn_tracking.previous_questions}"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
async def test_the_interviewer_does_not_word_a_question_like_the_ones_before_it(setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN two questions in a row about one piece of work that opened with the same clause
    WHEN the Interviewer is asked for a third about it
    THEN expect a question that is worded differently.
    """
    # GIVEN a session that stays on one piece of work after two questions that sound alike
    given_transcript = [
        ("What work have you done for someone else for pay?", "I wash cars at a garage on Saturdays."),
        ("When you were washing cars at the garage, how did you get the cars clean?", "I rinse them with a hose."),
        ("When you were washing cars at the garage, how did you deal with customers?", "I greet them and take the keys."),
    ]
    given_state = ConversationFlowState.new(SESSION_ID, BUNDLE)
    given_state.experiences.append(WASHING_CARS.model_copy(deep=True))
    given_state.turn_tracking.questions_used = len(given_transcript)
    given_state.turn_tracking.previous_questions = [question for question, _ in given_transcript]
    given_state.turn_tracking.last_assistant_message = given_transcript[-1][0]
    given_directive = a_depth_directive("exp_0", BUNDLE.flow.config.depth.guidance).model_copy(
        update={"continues_experience": True})

    # WHEN a third one is asked for
    actual_output, _ = await LLMInterviewer(BUNDLE).compose(
        state=given_state,
        directive=given_directive,
        transcript=given_transcript)

    # THEN expect a judge to find that it does not sound like the earlier ones
    actual_verdict = await Judge().judge(
        repeated_wording_prompt(actual_output.message,
                                previous_questions=given_state.turn_tracking.previous_questions,
                                experience_title=WASHING_CARS.title),
        on_failure=False)
    assert actual_verdict.verdict, f"'{actual_output.message}' sounds repetitive: {actual_verdict.reasoning}"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
async def test_the_interviewer_opens_with_a_warm_welcome(setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN a session in which nothing has been said yet
    WHEN the Interviewer phrases the opening move
    THEN expect a friendly welcome.
    """
    # GIVEN the opening move, and the state it is chosen in
    given_opener = next(case for case in CASES if case.id == "opener")

    # WHEN the Interviewer phrases it
    actual_output, _ = await LLMInterviewer(BUNDLE).compose(state=ConversationFlowState.new(SESSION_ID, BUNDLE),
                                                            directive=given_opener.directive,
                                                            transcript=[])

    # THEN expect a judge to find it welcoming
    actual_verdict = await Judge().judge(welcoming_prompt(actual_output.message), on_failure=False)
    assert actual_verdict.verdict, f"'{actual_output.message}' is not a warm welcome: {actual_verdict.reasoning}"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_interviewer")
async def test_a_question_the_flow_fixes_is_sent_word_for_word_with_no_model_call(setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN a move whose wording the flow spec fixes
    WHEN the Interviewer is asked to phrase it
    THEN expect the spec's own words, and no model call at all.
    """
    # GIVEN a topic the lite flow asks verbatim
    given_topic = BUNDLE.flow.config.topics[1]
    assert given_topic.ask_mode == "fixed"
    given_directive = NextDirective(action="ASK_TOPIC",
                                    ask_mode="fixed",
                                    target=CurrentTarget(kind="topic", id=given_topic.id),
                                    base_text=given_topic.question,
                                    phase="discovery",
                                    reason="topic_unasked")

    # WHEN the Interviewer phrases it
    actual_output, actual_stats = await LLMInterviewer(BUNDLE).compose(
        state=ConversationFlowState.new(SESSION_ID, BUNDLE),
        directive=given_directive,
        transcript=A_TRANSCRIPT)

    # THEN expect the spec's wording, unchanged, and nothing spent on it
    assert actual_output.message == given_topic.question
    assert not actual_stats
