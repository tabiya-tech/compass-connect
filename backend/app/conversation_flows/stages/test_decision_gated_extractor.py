# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 2: the decision model around the generative Extractor."""
from collections.abc import Sequence

import pytest

from app.conversation_flows._test_doubles import (
    A_TRANSCRIPT,
    AN_ANSWER,
    FAKE_PROMPT_TOKENS,
    FakeDecisionLLMFactory,
    answer_favouring,
    answering,
)
from app.conversation_flows._test_agent_doubles import ScriptedExtractor
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE, ClarifyUnknownTypeConfig
from app.conversation_flows.protocols import Extractor
from app.conversation_flows.stages._test_fixtures import (
    PAID_TOPIC,
    SELF,
    WAGED,
    added,
    fake_extraction,
    make_bundle,
    make_experience,
    make_state,
)
from app.conversation_flows.stages.decision_gated_extractor import (
    GATE_THRESHOLD,
    NO_OP_INTENTS,
    TYPE_THRESHOLD,
    DecisionGatedExtractor,
)
from app.conversation_flows.stages.prompts.extractor_decision_input import (
    INTENT_QUESTION_ID,
    RECORDS_WORK_QUESTION_ID,
    gate_questions,
)
from app.conversation_flows.stages.test_extractor import _parameters_of
from app.conversation_flows.state import (
    AddResponsibilitiesCall,
    CurrentTarget,
    ExtractionResult,
    ConversationFlowState,
    MarkTopicCoveredCall,
    UpdateExperienceCall,
)
from common_libs.llm.decision_models import DecisionQuestion, DecisionResponse

A_TITLE = "Selling tomatoes at the market"
CONFIDENT = (1 + GATE_THRESHOLD) / 2
"""Above both thresholds."""
UNSURE = TYPE_THRESHOLD - 0.1
"""Below both thresholds."""


def _state(bundle: FlowBundle, target: CurrentTarget | None = None, **overrides) -> ConversationFlowState:
    return make_state(bundle, current_target=target or CurrentTarget(kind="topic", id=PAID_TOPIC), **overrides)


def _gate(intent: str, intent_probability: float = CONFIDENT,
          records_work: str = "no", records_work_probability: float = CONFIDENT):
    """What the decision model answers to the gate questions."""
    return answering({INTENT_QUESTION_ID: (intent, intent_probability),
                      RECORDS_WORK_QUESTION_ID: (records_work, records_work_probability)})


A_GATE_THAT_LETS_THROUGH = _gate("PROVIDED_TARGET_INFO", records_work="yes")


def _every_type_answered(experience_type: str, probability: float):
    """What the decision model answers to every type question."""
    def answer(questions: Sequence[DecisionQuestion]) -> DecisionResponse:
        return DecisionResponse(answers=tuple(answer_favouring(question, experience_type, probability)
                                              for question in questions),
                                prompt_token_count=FAKE_PROMPT_TOKENS)

    return answer


def _types_answered_in_order(*answers: tuple[str, float]):
    """What the decision model answers to the type questions, one ``(type, probability)`` per question in order."""
    def answer(questions: Sequence[DecisionQuestion]) -> DecisionResponse:
        return DecisionResponse(answers=tuple(answer_favouring(question, experience_type, probability)
                                              for question, (experience_type, probability) in zip(questions, answers)),
                                prompt_token_count=FAKE_PROMPT_TOKENS)

    return answer


async def _extract(bundle: FlowBundle, state: ConversationFlowState, *,
                   decisions: FakeDecisionLLMFactory,
                   inner: ScriptedExtractor) -> tuple[ExtractionResult, list]:
    extractor = DecisionGatedExtractor(bundle, inner=inner, decision_llm_factory=decisions)
    return await extractor.extract(state=state, transcript=A_TRANSCRIPT, user_message=AN_ANSWER)


class TestContract:
    """Tests that the decision-gated Extractor is the Stage 2 the orchestrator expects."""

    def test_satisfies_the_extractor_protocol(self):
        # GIVEN a decision-gated extractor
        given_extractor: Extractor = DecisionGatedExtractor(make_bundle(), inner=ScriptedExtractor(),
                                                            decision_llm_factory=FakeDecisionLLMFactory())

        # THEN expect it to extract the way the protocol declares
        assert _parameters_of(given_extractor.extract) == _parameters_of(Extractor.extract, skip_self=True)


class TestTheGate:
    """Tests for the decision call that can settle a turn without the generative Extractor."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_intent", ["ASKED_CLARIFICATION", "VAGUE_OR_OFF_TOPIC", "USER_REQUESTED_STOP"])
    async def test_settles_a_confident_no_op_answer_without_the_generative_extractor(self, given_intent: str):
        # GIVEN a decision model confident that the answer is a no-op with nothing to record
        given_bundle = make_bundle()
        given_decisions = FakeDecisionLLMFactory(_gate(given_intent))
        given_inner = ScriptedExtractor(fake_extraction(added(A_TITLE, WAGED)))

        # WHEN the answer is extracted
        actual_result, actual_stats = await _extract(given_bundle, _state(given_bundle),
                                                     decisions=given_decisions, inner=given_inner)

        # THEN expect the intent the decision model chose, and nothing recorded
        assert actual_result.intent == given_intent
        assert actual_result.tool_calls == []
        assert actual_result.is_error_turn is False
        # AND expect the generative extractor not to have been called
        assert not given_inner.user_messages
        # AND expect the trace to show the fast path and only the decision call
        assert actual_result.decisions.fast_path is True
        assert [stats.model_kind for stats in actual_stats] == ["decision"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_intent, expected_reason", [
        ("RULED_OUT_TOPIC", "none_reported"),
        ("NO_MORE_INFO", "user_confirmed_complete"),
    ])
    async def test_marks_the_asked_topic_covered_when_the_answer_closes_it(self, given_intent: str,
                                                                            expected_reason: str):
        # GIVEN the last question asked about a topic
        given_bundle = make_bundle()
        given_state = _state(given_bundle, CurrentTarget(kind="topic", id=PAID_TOPIC))
        # AND a decision model confident that the answer closes it
        given_decisions = FakeDecisionLLMFactory(_gate(given_intent))
        given_inner = ScriptedExtractor(fake_extraction())

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions, inner=given_inner)

        # THEN expect the topic to be marked covered, as the generative extractor would have marked it
        assert actual_result.tool_calls == [MarkTopicCoveredCall(topic=PAID_TOPIC, reason=expected_reason)]
        assert not given_inner.user_messages

    @pytest.mark.asyncio
    async def test_marks_nothing_when_nothing_more_is_said_about_an_experience(self):
        # GIVEN the last question asked about an experience, not a topic
        given_bundle = make_bundle()
        given_state = _state(given_bundle, CurrentTarget(kind="experience", id="exp_0"),
                             experiences=[make_experience(A_TITLE, SELF)])
        # AND a decision model confident that the person has nothing more to add
        given_decisions = FakeDecisionLLMFactory(_gate("NO_MORE_INFO"))
        given_inner = ScriptedExtractor(fake_extraction())

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions, inner=given_inner)

        # THEN expect it settled with no tool calls
        assert actual_result.intent == "NO_MORE_INFO"
        assert actual_result.tool_calls == []
        assert not given_inner.user_messages

    @pytest.mark.asyncio
    async def test_lets_a_ruled_out_topic_through_when_the_last_question_was_not_about_a_topic(self):
        # GIVEN the last question asked for any other work, not a topic
        given_bundle = make_bundle()
        given_state = _state(given_bundle, CurrentTarget(kind="breadth"))
        # AND a decision model confident that the answer rules a topic out
        given_decisions = FakeDecisionLLMFactory(_gate("RULED_OUT_TOPIC"), _every_type_answered(WAGED, CONFIDENT))
        given_inner = ScriptedExtractor(fake_extraction(intent="RULED_OUT_TOPIC"))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions, inner=given_inner)

        # THEN expect the generative extractor to work out which topic it is
        assert given_inner.user_messages == [AN_ANSWER]
        assert actual_result.decisions.fast_path is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_gate", [
        _gate("USER_REQUESTED_STOP", intent_probability=UNSURE),
        _gate("USER_REQUESTED_STOP", records_work_probability=UNSURE),
        _gate("USER_REQUESTED_STOP", records_work="yes"),
        _gate("PROVIDED_TARGET_INFO"),
        _gate("PROVIDED_OTHER_TOPIC_INFO"),
    ], ids=["unsure_of_the_intent", "unsure_nothing_is_recorded", "work_to_record", "answered", "other_topic"])
    async def test_lets_the_answer_through_unless_it_is_confident_there_is_nothing_to_record(self, given_gate):
        # GIVEN a decision model that is not confident the answer records nothing
        given_bundle = make_bundle()
        given_decisions = FakeDecisionLLMFactory(given_gate, _every_type_answered(WAGED, CONFIDENT))
        given_extraction = fake_extraction(added(A_TITLE, WAGED))
        given_inner = ScriptedExtractor(given_extraction)

        # WHEN the answer is extracted
        actual_result, actual_stats = await _extract(given_bundle, _state(given_bundle),
                                                     decisions=given_decisions, inner=given_inner)

        # THEN expect the generative extractor to read it
        assert given_inner.user_messages == [AN_ANSWER]
        assert actual_result.tool_calls == given_extraction.tool_calls
        assert actual_result.decisions.fast_path is False
        # AND expect the stats of the gate, the generative call and the type check
        assert [stats.model_kind for stats in actual_stats] == ["decision", None, "decision"]

    @pytest.mark.asyncio
    async def test_falls_back_to_the_generative_extractor_when_the_decision_model_fails(self):
        # GIVEN a decision model that fails on every call
        given_bundle = make_bundle()
        given_decisions = FakeDecisionLLMFactory(RuntimeError("the decision model is down"))
        given_extraction = fake_extraction(added(A_TITLE, WAGED))
        given_inner = ScriptedExtractor(given_extraction)

        # WHEN the answer is extracted
        actual_result, actual_stats = await _extract(given_bundle, _state(given_bundle),
                                                     decisions=given_decisions, inner=given_inner)

        # THEN expect the generative extractor's result, unchanged and not an error turn
        assert actual_result.tool_calls == given_extraction.tool_calls
        assert actual_result.intent == given_extraction.intent
        assert actual_result.is_error_turn is False
        # AND expect the failed decision calls to show in the stats
        assert [stats.model_kind for stats in actual_stats] == ["decision", None, "decision"]
        assert all(stats.error for stats in actual_stats if stats.model_kind == "decision")


class TestTheTypeCheck:
    """Tests for the decision call that checks the types the generative Extractor chose."""

    @pytest.mark.asyncio
    async def test_keeps_a_type_the_decision_model_is_confident_in(self):
        # GIVEN the generative extractor adds an experience with a type
        given_bundle = make_bundle()
        given_extraction = fake_extraction(added(A_TITLE, WAGED))
        # AND the decision model is confident in that type
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, _every_type_answered(WAGED, CONFIDENT))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, _state(given_bundle),
                                          decisions=given_decisions, inner=ScriptedExtractor(given_extraction))

        # THEN expect the type to be kept
        assert actual_result.tool_calls == given_extraction.tool_calls
        assert actual_result.decisions.types_left_unknown == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_answer", [
        _every_type_answered(WAGED, UNSURE),
        _every_type_answered(SELF, CONFIDENT),
    ], ids=["unsure_of_the_type", "confident_in_another_type"])
    async def test_leaves_a_new_experience_unknown_when_the_decision_model_is_not_confident_in_its_type(
            self, given_answer):
        # GIVEN the generative extractor adds an experience with a type
        given_bundle = make_bundle()
        given_call = added(A_TITLE, WAGED, "I sold tomatoes")
        # AND the decision model is not confident in that type
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, given_answer)

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, _state(given_bundle), decisions=given_decisions,
                                          inner=ScriptedExtractor(fake_extraction(given_call)))

        # THEN expect the experience to be added with its type left unknown, so the planner asks about it
        assert actual_result.tool_calls == [given_call.model_copy(update={"experience_type": UNKNOWN_EXPERIENCE_TYPE})]
        # AND expect the trace to name it
        assert actual_result.decisions.types_left_unknown == [given_call.title]

    @pytest.mark.asyncio
    async def test_keeps_the_type_an_update_sets_without_checking_it(self):
        # GIVEN a recorded experience of unknown type, and an extraction that sets its type, as when the person
        # answers the question about its type
        given_bundle = make_bundle()
        given_state = _state(given_bundle, experiences=[make_experience(A_TITLE, UNKNOWN_EXPERIENCE_TYPE)])
        given_type_change = UpdateExperienceCall(experience_id=given_state.experiences[0].experience_id,
                                                 experience_type=WAGED)
        # AND a decision model that would not be confident in that type
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, _every_type_answered(WAGED, UNSURE))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions,
                                          inner=ScriptedExtractor(fake_extraction(given_type_change)))

        # THEN expect the type the person gave to be kept
        assert actual_result.tool_calls == [given_type_change]
        assert actual_result.decisions.types_left_unknown == []
        # AND expect the decision model to have been asked only the gate
        assert given_decisions.call_count == 1

    @pytest.mark.asyncio
    async def test_keeps_a_doubted_type_when_unknown_would_merge_it_into_another_experience(self):
        # GIVEN a recorded experience of one type
        given_bundle = make_bundle()
        given_state = _state(given_bundle, experiences=[make_experience(A_TITLE, WAGED)])
        # AND an extraction that adds an experience with the same title and another type, which keeps them apart
        given_call = added(A_TITLE, SELF, "I sold my own tomatoes")
        # AND a decision model that is not confident in that type
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, _every_type_answered(SELF, UNSURE))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions,
                                          inner=ScriptedExtractor(fake_extraction(given_call)))

        # THEN expect the type to be kept, as UNKNOWN would merge it into the recorded experience
        assert actual_result.tool_calls == [given_call]
        assert actual_result.decisions.types_left_unknown == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_doubted_first", [False, True], ids=["doubted_added_later", "doubted_added_first"])
    async def test_keeps_a_doubted_type_when_unknown_would_merge_it_into_an_experience_of_the_same_answer(
            self, given_doubted_first):
        # GIVEN nothing recorded yet
        given_bundle = make_bundle()
        given_state = _state(given_bundle)
        # AND an extraction that adds two experiences with the same title and different types, which keeps them apart
        given_doubted = added(A_TITLE, SELF, "I sold my own tomatoes")
        given_confident = added(A_TITLE, WAGED, "I sold tomatoes for my employer")
        given_calls = [given_doubted, given_confident] if given_doubted_first else [given_confident, given_doubted]
        # AND a decision model that is confident in one type and not the other
        given_type_answers = [(SELF, UNSURE) if call is given_doubted else (WAGED, CONFIDENT) for call in given_calls]
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, _types_answered_in_order(*given_type_answers))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions,
                                          inner=ScriptedExtractor(fake_extraction(*given_calls)))

        # THEN expect both types to be kept, as UNKNOWN would merge the two experiences into one
        assert actual_result.tool_calls == given_calls
        assert actual_result.decisions.types_left_unknown == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_clarify", [None, ClarifyUnknownTypeConfig(enabled=False)],
                             ids=["unset", "disabled"])
    async def test_skips_the_type_check_when_the_flow_does_not_clarify_unknown_types(self, given_clarify):
        # GIVEN a flow that never asks about an UNKNOWN type
        given_strategy = make_bundle().flow.config.strategy.model_copy(update={"clarify_unknown_type": given_clarify})
        given_bundle = make_bundle(strategy=given_strategy)
        # AND an extraction that adds a typed experience
        given_extraction = fake_extraction(added(A_TITLE, WAGED))
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH)

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, _state(given_bundle), decisions=given_decisions,
                                          inner=ScriptedExtractor(given_extraction))

        # THEN expect only the gate to have been asked, and the type to be kept
        assert given_decisions.call_count == 1
        assert actual_result.tool_calls == given_extraction.tool_calls

    @pytest.mark.asyncio
    async def test_asks_only_about_the_calls_that_set_a_type(self):
        # GIVEN an extraction with a typed experience, an unknown one, and new responsibilities
        given_bundle = make_bundle()
        given_state = _state(given_bundle, experiences=[make_experience(A_TITLE, SELF)])
        given_typed = added("Washing cars", WAGED)
        given_extraction = fake_extraction(
            AddResponsibilitiesCall(experience_id=given_state.experiences[0].experience_id,
                                    responsibilities=["I weighed the tomatoes"]),
            added("Something I did", UNKNOWN_EXPERIENCE_TYPE),
            given_typed,
        )
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, _every_type_answered(WAGED, CONFIDENT))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, given_state, decisions=given_decisions,
                                          inner=ScriptedExtractor(given_extraction))

        # THEN expect one type question, about the typed experience, in one call after the gate
        assert given_decisions.call_count == 2
        actual_type_questions = given_decisions.questions[1]
        assert len(actual_type_questions) == 1
        assert given_typed.title in actual_type_questions[0].question
        # AND expect every call to be kept
        assert actual_result.tool_calls == given_extraction.tool_calls

    @pytest.mark.asyncio
    async def test_skips_the_type_check_when_nothing_was_typed(self):
        # GIVEN an extraction that records no type
        given_bundle = make_bundle()
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH)

        # WHEN the answer is extracted
        actual_result, actual_stats = await _extract(given_bundle, _state(given_bundle), decisions=given_decisions,
                                                     inner=ScriptedExtractor(fake_extraction()))

        # THEN expect only the gate to have been asked
        assert given_decisions.call_count == 1
        assert [stats.model_kind for stats in actual_stats] == ["decision", None]
        assert actual_result.decisions.fast_path is False

    @pytest.mark.asyncio
    async def test_keeps_the_generative_types_when_the_type_check_fails(self):
        # GIVEN a decision model whose gate answers, but whose type check fails
        given_bundle = make_bundle()
        given_extraction = fake_extraction(added(A_TITLE, WAGED))
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH, RuntimeError("the decision model is down"))

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, _state(given_bundle), decisions=given_decisions,
                                          inner=ScriptedExtractor(given_extraction))

        # THEN expect the generative types to be kept
        assert actual_result.tool_calls == given_extraction.tool_calls
        assert actual_result.decisions.types_left_unknown == []

    @pytest.mark.asyncio
    async def test_returns_an_error_turn_of_the_generative_extractor_as_it_is(self):
        # GIVEN a generative extractor that failed this turn
        given_bundle = make_bundle()
        given_error_turn = fake_extraction(is_error_turn=True)
        given_decisions = FakeDecisionLLMFactory(A_GATE_THAT_LETS_THROUGH)

        # WHEN the answer is extracted
        actual_result, _ = await _extract(given_bundle, _state(given_bundle), decisions=given_decisions,
                                          inner=ScriptedExtractor(given_error_turn))

        # THEN expect the error turn, with no type check after it
        assert actual_result == given_error_turn
        assert given_decisions.call_count == 1


def test_the_no_op_intents_are_intents_the_extractor_knows():
    # GIVEN the intents the gate may settle a turn on
    # THEN expect every one to be an option of the gate's intent question
    assert NO_OP_INTENTS <= set(gate_questions()[0].options)
