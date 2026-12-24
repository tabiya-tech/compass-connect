# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_experience, make_state
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    ConversationFlowState,
    MarkTopicCoveredCall,
    ToolCall,
    UpdateExperienceCall,
)
from app.conversation_flows.tools import executor
from app.conversation_flows.tools.executor import execute_tool_calls

SELF = "SELF_EMPLOYMENT"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _execute(state: ConversationFlowState, bundle: FlowBundle, *calls: ToolCall):
    return execute_tool_calls(state, list(calls),
                              types=bundle.experience_types.config, flow=bundle.flow.config)


class TestExecuteToolCalls:
    """Tests for dispatching a turn's tool calls into the ledger."""

    def test_runs_every_call_in_order(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN a turn reports an experience, adds to it and rules a topic out
        actual_result = _execute(
            given_state, given_bundle,
            AddExperienceCall(title="Selling tomatoes", experience_type=SELF, responsibilities=["I sell tomatoes"]),
            AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I count the money"]),
            MarkTopicCoveredCall(topic="unpaid", reason="none_reported"))

        # THEN expect one result per call, all successful, applied in the order they were given
        assert [result.tool for result in actual_result.tool_results] == [
            "add_experience", "add_responsibilities", "mark_topic_covered"]
        assert all(result.ok for result in actual_result.tool_results)
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes", "I count the money"]
        assert given_state.topic_coverage["unpaid"].status == "COVERED"

    def test_returns_no_results_for_a_turn_with_no_tool_calls(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN a turn carries no tool calls
        actual_result = _execute(given_state, given_bundle)

        # THEN expect nothing recorded
        assert not actual_result.tool_results
        assert not given_state.experiences

    def test_one_bad_call_does_not_stop_the_calls_after_it(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN a turn targets an experience the Extractor made up, then a real one
        actual_result = _execute(
            given_state, given_bundle,
            AddResponsibilitiesCall(experience_id="exp_99", responsibilities=["I count the money"]),
            AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I sell tomatoes"]))

        # THEN expect the bad call to be reported and the good one still applied
        assert actual_result.tool_results[0].ok is False
        assert "exp_99" in actual_result.tool_results[0].error
        assert actual_result.tool_results[1].ok is True
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes"]

    def test_an_unexpected_error_inside_a_tool_is_reported_instead_of_failing_the_turn(
            self, given_bundle: FlowBundle, monkeypatch: pytest.MonkeyPatch):
        # GIVEN a tool that blows up on a call the schema accepted
        given_state = make_state(given_bundle)

        def _explode(*_args, **_kwargs):
            raise RuntimeError("the ledger is on fire")

        monkeypatch.setitem(executor._HANDLERS, AddExperienceCall, _explode)  # pylint: disable=protected-access

        # WHEN the turn is recorded
        actual_result = _execute(given_state, given_bundle,
                                 AddExperienceCall(title="Selling tomatoes", experience_type=SELF))

        # THEN expect the failure to be reported as a refused call, with the turn intact
        assert actual_result.tool_results[0].ok is False
        assert "RuntimeError: the ledger is on fire" == actual_result.tool_results[0].error
        assert actual_result.tool_results[0].tool == "add_experience"

    def test_a_tool_call_with_no_handler_is_reported_instead_of_failing_the_turn(
            self, given_bundle: FlowBundle, monkeypatch: pytest.MonkeyPatch):
        # GIVEN an executor that no longer knows how to update an experience
        given_state = make_state(given_bundle)
        given_handlers = dict(executor._HANDLERS)  # pylint: disable=protected-access
        given_handlers.pop(UpdateExperienceCall)
        monkeypatch.setattr(executor, "_HANDLERS", given_handlers)

        # WHEN such a call arrives
        actual_result = _execute(given_state, given_bundle, UpdateExperienceCall(experience_id="exp_0", title="x"))

        # THEN expect it to be refused rather than crash the turn
        assert actual_result.tool_results[0].ok is False
        assert "no handler" in actual_result.tool_results[0].error
