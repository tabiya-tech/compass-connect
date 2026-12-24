"""
Layer B: the Extractor (Stage 2) on its own, against a real model.

The conversation evaluations score extraction end to end, which tells you that something is wrong but
not which stage is wrong. These cases put one answer in front of the Extractor at a time, with the
ledger it would have had, and check what it made of it. When the end-to-end recall drops, this is
where you find out whether the Extractor stopped hearing people or the Interviewer stopped asking.

    cd backend
    poetry run pytest -m "evaluation_test" evaluation_tests/conversation_flows/test_extractor_agent.py
"""
import logging
from dataclasses import dataclass, field

import pytest

from app.conversation_flows.config.loader import FlowBundle, load_flow_bundle
from app.conversation_flows.stages.decision_gated_extractor import DecisionGatedExtractor
from app.conversation_flows.stages.extractor import LLMExtractor
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    CurrentTarget,
    ExtractionIntent,
    ExtractionResult,
    ConversationFlowExperience,
    ConversationFlowState,
)
from evaluation_tests.conversation_flows._test_builders import (
    LITE_FLOW_ID,
    OWN_ACCOUNT_TOPIC,
    PAID_TOPIC,
    REGION_CONTEXT_ID,
    SELF,
    SESSION_ID,
    UNKNOWN_TYPE,
    UNPAID_TOPIC,
    UNPAID_TYPE,
    WAGED,
)
from evaluation_tests.conversation_flows.judges import Judge, responsibility_covered_prompt

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractionCase:  # pylint: disable=too-many-instance-attributes  # one case per field it pins down
    """One answer put to the Extractor, and what it should make of it."""
    id: str
    question: str
    """The question the person is answering, which is what the ledger says we last asked."""
    answer: str
    intent: ExtractionIntent
    expects_experiences: tuple[str, ...] = ()
    """One expected title per experience the answer introduces, in any order."""
    expects_type: str | None = None
    """The experience type the first new experience should be given."""
    expects_responsibilities: tuple[str, ...] = ()
    """What the person said they do, which the Extractor should record however it words it."""
    expects_no_tool_calls: bool = False
    ledger: tuple[ConversationFlowExperience, ...] = field(default=())
    """What has already been collected, when the answer only makes sense against it."""
    target: CurrentTarget | None = None
    """What the last question was about. Defaults to the first topic."""


def an_experience(experience_id: str, title: str, experience_type: str,
                  *responsibilities: str) -> ConversationFlowExperience:
    """One experience already in the ledger when the answer arrives."""
    return ConversationFlowExperience(experience_id=experience_id, title=title, experience_type=experience_type,
                             responsibilities=list(responsibilities),
                             reported_under_topic_id=PAID_TOPIC)


CASES: list[ExtractionCase] = [
    ExtractionCase(
        id="one_waged_job",
        question="What work have you done for someone else for pay?",
        answer="I wash cars at a garage in Industrial Area on Saturdays. The owner pays me per car.",
        intent="PROVIDED_TARGET_INFO",
        expects_experiences=("washing cars",),
        expects_type=WAGED,
    ),
    ExtractionCase(
        id="two_jobs_in_one_answer",
        question="What work have you done for someone else for pay?",
        answer="I wash cars at a garage on Saturdays, and last year I carried bricks on a building "
               "site for two weeks. Both were paid.",
        intent="PROVIDED_TARGET_INFO",
        expects_experiences=("washing cars", "carrying bricks"),
    ),
    ExtractionCase(
        id="own_business_is_self_employment",
        question="What have you done on your own to earn money?",
        answer="I buy bales of second-hand clothes at Gikomba and sell them at my own stall on Sundays.",
        intent="PROVIDED_TARGET_INFO",
        expects_experiences=("selling second-hand clothes",),
        expects_type=SELF,
        target=CurrentTarget(kind="topic", id=OWN_ACCOUNT_TOPIC),
    ),
    ExtractionCase(
        id="care_work_is_unpaid",
        question="Besides work for money, have you cared for children or older relatives?",
        answer="I look after my grandmother. I cook for her, help her wash and take her to the clinic.",
        intent="PROVIDED_TARGET_INFO",
        expects_experiences=("caring for my grandmother",),
        expects_type=UNPAID_TYPE,
        expects_responsibilities=("cooks for her", "helps her wash", "takes her to the clinic"),
        target=CurrentTarget(kind="topic", id=UNPAID_TOPIC),
    ),
    ExtractionCase(
        id="help_in_a_relative_s_shop_is_unclear",
        question="What have you done on your own to earn money?",
        answer="I help in my aunt's shop on weekends.",
        intent="PROVIDED_TARGET_INFO",
        expects_experiences=("helping in my aunt's shop",),
        expects_type=UNKNOWN_TYPE,
        target=CurrentTarget(kind="topic", id=OWN_ACCOUNT_TOPIC),
    ),
    ExtractionCase(
        id="depth_answer_adds_tasks_to_the_experience_asked_about",
        question="What did you do to get the cars clean?",
        answer="I rinse them with a hose, scrub the wheels with a brush and dry them with a cloth.",
        intent="PROVIDED_TARGET_INFO",
        expects_responsibilities=("rinses them with a hose", "scrubs the wheels", "dries them with a cloth"),
        ledger=(an_experience("exp_0", "Washing cars at a garage", WAGED),),
        target=CurrentTarget(kind="experience", id="exp_0"),
    ),
    ExtractionCase(
        id="nothing_more_to_add",
        question="Have you done any other paid work for someone else that we have not talked about yet?",
        answer="No, that is all.",
        intent="NO_MORE_INFO",
        expects_no_tool_calls=True,
        ledger=(an_experience("exp_0", "Washing cars at a garage", WAGED),),
    ),
    ExtractionCase(
        id="the_topic_does_not_apply_at_all",
        question="What work have you done for someone else for pay?",
        answer="I have never had a job. I finished school last month.",
        intent="RULED_OUT_TOPIC",
    ),
    ExtractionCase(
        id="the_person_asks_what_we_mean",
        question="What have you done on your own to earn money?",
        answer="What do you mean by on my own?",
        intent="ASKED_CLARIFICATION",
        expects_no_tool_calls=True,
        target=CurrentTarget(kind="topic", id=OWN_ACCOUNT_TOPIC),
    ),
    ExtractionCase(
        id="the_person_asks_to_stop",
        question="What did you do to get the cars clean?",
        answer="Sorry, I need to go now. I want to stop here.",
        intent="USER_REQUESTED_STOP",
        expects_no_tool_calls=True,
        ledger=(an_experience("exp_0", "Washing cars at a garage", WAGED),),
        target=CurrentTarget(kind="experience", id="exp_0"),
    ),
]


def _the_extractor(bundle: FlowBundle) -> DecisionGatedExtractor:
    """Stage 2 as the harness runs it: the decision model around the generative Extractor."""
    return DecisionGatedExtractor(bundle, inner=LLMExtractor(bundle))


def _a_state(case: ExtractionCase) -> ConversationFlowState:
    """The session state the Extractor would have had when that answer arrived."""
    state = ConversationFlowState.new(SESSION_ID, load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID))
    state.turn_tracking.current_target = case.target or CurrentTarget(kind="topic", id=PAID_TOPIC)
    state.turn_tracking.last_assistant_message = case.question
    state.turn_tracking.questions_used = 1
    for experience in case.ledger:
        state.experiences.append(experience.model_copy(deep=True))
    state.experience_id_counter = len(case.ledger)
    return state


def _added(result: ExtractionResult) -> list[AddExperienceCall]:
    return [call for call in result.tool_calls if isinstance(call, AddExperienceCall)]


def _responsibilities(result: ExtractionResult) -> list[str]:
    """Everything the extraction would write into the ledger, whichever call it came on."""
    recorded: list[str] = []
    for call in result.tool_calls:
        if isinstance(call, (AddExperienceCall, AddResponsibilitiesCall)):
            recorded += list(call.responsibilities)
    return recorded


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_extractor")
@pytest.mark.parametrize("given_case", CASES, ids=[case.id for case in CASES])
async def test_the_extractor_reads_an_answer_the_way_the_spec_asks(given_case: ExtractionCase,
                                                                   setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN one answer from a jobseeker, and the ledger the harness had when it arrived
    WHEN the Extractor reads it
    THEN expect the intent, the experiences and the responsibilities the spec asks for.
    """
    # GIVEN the Extractor of the bundled lite flow, and the state that answer arrived in
    given_bundle = load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID)
    given_extractor = _the_extractor(given_bundle)
    given_state = _a_state(given_case)

    # WHEN it reads the answer
    actual_result, actual_stats = await given_extractor.extract(
        state=given_state,
        transcript=[(given_case.question, given_case.answer)],
        user_message=given_case.answer)
    logger.info("'%s' read as %s", given_case.id, actual_result.model_dump_json(indent=2))

    # THEN expect the call to have succeeded and to have cost something, i.e. a model really answered
    assert not actual_result.is_error_turn, "the Extractor's model call failed"
    assert actual_stats

    # AND expect the intent the spec classifies that answer as
    assert actual_result.intent == given_case.intent

    # AND expect it to have reasoned before it emitted any call, as the spec requires
    assert actual_result.reasoning.strip()

    # AND expect an answer that reports nothing to record nothing
    if given_case.expects_no_tool_calls:
        assert not actual_result.tool_calls

    # AND expect each piece of work the person described to have been recorded, once
    assert len(_added(actual_result)) == len(given_case.expects_experiences)
    for expected_title in given_case.expects_experiences:
        assert any(_looks_like(expected_title, call.title) for call in _added(actual_result)), \
            f"nothing in {[call.title for call in _added(actual_result)]} reads as '{expected_title}'"

    # AND expect the experience type the flow's own types spec asks for
    if given_case.expects_type is not None:
        assert _added(actual_result)[0].experience_type == given_case.expects_type

    # AND expect no responsibility that nobody mentioned
    assert len(_responsibilities(actual_result)) <= max(3, len(given_case.expects_responsibilities) + 1), \
        "the Extractor recorded more tasks than the person listed"


@pytest.mark.asyncio
@pytest.mark.evaluation_test("compass_lite_extractor")
@pytest.mark.parametrize("given_case", [case for case in CASES if case.expects_responsibilities],
                         ids=[case.id for case in CASES if case.expects_responsibilities])
async def test_the_extractor_captures_what_the_person_said_they_do(given_case: ExtractionCase,
                                                                   setup_multi_locale_app_config):  # pylint: disable=unused-argument
    """
    GIVEN an answer in which the person lists what they do
    WHEN the Extractor reads it
    THEN expect every one of those things in the ledger, in whatever words it chose.
    """
    # GIVEN the Extractor of the bundled lite flow
    given_extractor = _the_extractor(load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID))

    # WHEN it reads the answer
    actual_result, _ = await given_extractor.extract(state=_a_state(given_case),
                                                     transcript=[(given_case.question, given_case.answer)],
                                                     user_message=given_case.answer)
    actual_recorded = _responsibilities(actual_result)

    # THEN expect a judge to find each thing the person said in what was recorded
    judge = Judge()
    actual_covered = await judge.judge_all(
        [responsibility_covered_prompt(responsibility, recorded=actual_recorded,
                                       experience_title=given_case.expects_experiences[0]
                                       if given_case.expects_experiences else given_case.ledger[0].title)
         for responsibility in given_case.expects_responsibilities],
        on_failure=True)
    assert all(actual_covered), (
        f"{sum(1 for covered in actual_covered if not covered)} of "
        f"{len(given_case.expects_responsibilities)} things the person said are missing from "
        f"{actual_recorded}")


def _looks_like(expected: str, actual: str) -> bool:
    """Whether a title the Extractor chose is recognizably the work the case describes."""
    words = {word for word in expected.lower().split() if len(word) > 3}
    return bool(words) and len(words & set(actual.lower().split())) >= max(1, len(words) - 1)
