# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 7, which writes the turn's outcome into the session state."""
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_state
from app.conversation_flows.stages.commit import commit
from app.conversation_flows.state import CurrentTarget, GuardrailResult, NextDirective

A_QUESTION = "What did you do to get the cars clean?"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _a_directive(action: str = "ASK_DEPTH") -> NextDirective:
    return NextDirective(action=action,
                         ask_mode="adapted",
                         target=CurrentTarget(kind="closing" if action == "CLOSE" else "experience"),
                         phase="closing" if action == "CLOSE" else "depth",
                         reason="all_goals_met" if action == "CLOSE" else "depth_new")


def _a_result(message: str, action: str = "ASK_DEPTH") -> GuardrailResult:
    return GuardrailResult(message=message, action=action)


class TestCommit:
    """Tests for what one turn leaves behind."""

    def test_a_question_is_remembered_so_it_is_not_asked_again(self, given_bundle: FlowBundle):
        # GIVEN a session that has not asked anything yet
        given_state = make_state(given_bundle, last_assistant_message=None)

        # WHEN a question is committed
        commit(given_state, directive=_a_directive(), guardrail_result=_a_result(A_QUESTION))

        # THEN expect it to be both the last message and one of the questions already asked
        assert given_state.turn_tracking.last_assistant_message == A_QUESTION
        assert given_state.turn_tracking.previous_questions == [A_QUESTION]

    def test_a_message_that_asks_nothing_is_not_counted_as_a_question(self, given_bundle: FlowBundle):
        # GIVEN a session that has not asked anything yet
        given_state = make_state(given_bundle, last_assistant_message=None)

        # WHEN a message that asks nothing is committed
        commit(given_state, directive=_a_directive(), guardrail_result=_a_result("Thank you for telling me that."))

        # THEN expect it to be remembered as the last message only
        assert given_state.turn_tracking.last_assistant_message == "Thank you for telling me that."
        assert given_state.turn_tracking.previous_questions == []

    def test_a_closing_message_finishes_the_session(self, given_bundle: FlowBundle):
        # GIVEN a session partway through an interview
        given_state = make_state(given_bundle)

        # WHEN the closing message is committed with the reason the planner gave
        commit(given_state,
               directive=_a_directive("CLOSE"),
               guardrail_result=_a_result(given_bundle.flow.config.closing.text, action="CLOSE"),
               finish_reason="all_goals_met")

        # THEN expect the session to be finished, and to say why
        assert given_state.finished is True
        assert given_state.finish_reason == "all_goals_met"
        assert given_state.turn_tracking.phase == "closing"

    def test_a_close_with_no_reason_given_is_a_budget_close(self, given_bundle: FlowBundle):
        # GIVEN a session partway through an interview
        given_state = make_state(given_bundle)

        # WHEN Stage 6 closes a turn the planner did not close, so it gives no reason
        commit(given_state,
               directive=_a_directive(),
               guardrail_result=_a_result(given_bundle.flow.config.closing.text, action="CLOSE"))

        # THEN expect it to be recorded as the budget running out, which is the only way to get here
        assert given_state.finished is True
        assert given_state.finish_reason == "budget_reached"

    def test_a_question_leaves_the_session_open(self, given_bundle: FlowBundle):
        # GIVEN a session partway through an interview
        given_state = make_state(given_bundle)

        # WHEN a question is committed
        commit(given_state, directive=_a_directive(), guardrail_result=_a_result(A_QUESTION))

        # THEN expect the interview to carry on
        assert given_state.finished is False
        assert given_state.finish_reason is None
