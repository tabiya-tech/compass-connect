# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 6, second pass: the decision model's checks on the Interviewer's draft."""
import pytest

from app.conversation_flows._test_doubles import FakeDecisionLLMFactory, answering
from app.conversation_flows.protocols import SemanticGuardrails
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages._test_fixtures import SELF, make_bundle, make_experience, make_state
from app.conversation_flows.stages import decision_guardrails
from app.conversation_flows.stages.decision_guardrails import VIOLATION_THRESHOLD, DecisionGuardrails
from app.conversation_flows.stages.prompts import guardrails_decision_input
from app.conversation_flows.stages.test_extractor import _parameters_of
from app.conversation_flows.state import CurrentTarget, ConversationFlowState, NextDirective
from common_libs.llm.decision_models import NO, YES

A_DRAFT = "What did you do to get the stall ready each morning?"
A_TRANSCRIPT = [("What work have you done for pay?", "I sold tomatoes at the market.")]
CONFIDENT = (1 + VIOLATION_THRESHOLD) / 2
"""Above the threshold."""
UNSURE = VIOLATION_THRESHOLD - 0.1
"""Below the threshold."""


def _directive() -> NextDirective:
    return NextDirective(action="ASK_DEPTH", ask_mode="adapted",
                         target=CurrentTarget(kind="experience", id="exp_0"),
                         phase="depth", reason="depth_new", target_experience_id="exp_0")


def _state() -> ConversationFlowState:
    state = make_state(make_bundle(), experiences=[make_experience("Selling tomatoes", SELF)])
    state.turn_tracking.previous_questions = ["What work have you done for pay?"]
    return state


def _nothing_broken():
    """What the decision model answers when it is confident the draft breaks no rule."""
    return answering({}, otherwise=(1, CONFIDENT))


async def _check(decisions: FakeDecisionLLMFactory) -> tuple[list[str], list]:
    checker = DecisionGuardrails(make_bundle(), decision_llm_factory=decisions)
    return await checker.check(state=_state(), directive=_directive(), transcript=A_TRANSCRIPT, draft=A_DRAFT)


class TestContract:
    """Tests that the decision guardrails are the second pass the orchestrator expects."""

    def test_satisfies_the_semantic_guardrails_protocol(self):
        # GIVEN the decision guardrails and the protocol the orchestrator calls
        # WHEN their check methods are compared
        # THEN expect the same parameters
        assert _parameters_of(DecisionGuardrails.check) == _parameters_of(SemanticGuardrails.check)


class TestCheck:
    """Tests for the rules a draft is found to break."""

    @pytest.mark.asyncio
    async def test_asks_every_rule_in_one_call_about_the_draft(self):
        # GIVEN a decision model that finds nothing wrong
        given_decisions = FakeDecisionLLMFactory(_nothing_broken())

        # WHEN a draft is checked
        actual_violations, actual_stats = await _check(given_decisions)

        # THEN expect one call, with the preamble and a context that ends with the draft
        assert given_decisions.call_count == 1
        assert given_decisions.preambles == [guardrails_decision_input.build_preamble(make_bundle())]
        assert given_decisions.contexts[0].endswith(A_DRAFT)
        # AND expect no violation, and the stats of that one decision call
        assert actual_violations == []
        assert [stats.model_kind for stats in actual_stats] == ["decision"]

    @pytest.mark.asyncio
    async def test_a_rule_the_model_is_confident_is_broken_is_a_violation(self):
        # GIVEN a decision model confident that the draft switches language, and that nothing else is wrong
        given_decisions = FakeDecisionLLMFactory(answering({guardrails.OTHER_LANGUAGE_VIOLATION: (YES, CONFIDENT)},
                                                           otherwise=(1, CONFIDENT)))

        # WHEN a draft is checked
        actual_violations, _ = await _check(given_decisions)

        # THEN expect that one violation
        assert actual_violations == [guardrails.OTHER_LANGUAGE_VIOLATION]

    @pytest.mark.asyncio
    async def test_a_rule_the_model_only_suspects_is_broken_is_not_a_violation(self):
        # GIVEN a decision model that suspects a paraphrased repeat, but is not confident of it
        given_decisions = FakeDecisionLLMFactory(answering({guardrails.PARAPHRASED_REPEAT_VIOLATION: (YES, UNSURE)},
                                                           otherwise=(1, CONFIDENT)))

        # WHEN a draft is checked
        actual_violations, _ = await _check(given_decisions)

        # THEN expect no violation
        assert actual_violations == []

    @pytest.mark.asyncio
    async def test_reports_every_broken_rule_in_the_order_it_was_asked(self):
        # GIVEN a decision model confident that every rule is broken
        given_decisions = FakeDecisionLLMFactory(answering({}, otherwise=(0, CONFIDENT)))

        # WHEN a draft is checked
        actual_violations, _ = await _check(given_decisions)

        # THEN expect every rule asked about, in order
        assert actual_violations == [question.id for question in given_decisions.questions[0]]
        assert given_decisions.questions[0][0].options[0] == YES
        assert NO in given_decisions.questions[0][0].options

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_failure", ["error", "timeout"])
    async def test_a_failed_call_finds_no_violation(self, given_failure: str, monkeypatch):
        # GIVEN a decision model that fails, or does not answer in time
        if given_failure == "timeout":
            monkeypatch.setattr(decision_guardrails, "DECISION_TIMEOUT_SECONDS", 0.01)
            given_decisions = FakeDecisionLLMFactory(_nothing_broken(), delay_seconds=1.0)
        else:
            given_decisions = FakeDecisionLLMFactory(RuntimeError("the API is down"))

        # WHEN a draft is checked
        actual_violations, actual_stats = await _check(given_decisions)

        # THEN expect no violation, so the draft keeps the deterministic verdict
        assert actual_violations == []
        # AND expect the failed call in the stats
        assert len(actual_stats) == 1
        assert actual_stats[0].error
