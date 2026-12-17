# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import added, fake_extraction, make_bundle, make_state
from app.conversation_flows.stages.record import record
from app.conversation_flows.state import AddResponsibilitiesCall, CurrentTarget, MarkTopicCoveredCall

SELF = "SELF_EMPLOYMENT"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


class TestRecord:
    """Tests for Stage 3, which applies what the Extractor read to the ledger."""

    def test_applies_the_extractors_tool_calls_with_the_pinned_specs(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger while the first topic is being asked
        given_state = make_state(given_bundle, active_topic_index=0,
                                 current_target=CurrentTarget(kind="topic", id="paid_for_someone_else"))
        # AND an extraction that reports one experience and rules another topic out
        given_extraction = fake_extraction(
            added("Shop assistant", "FORMAL_SECTOR_WAGED_EMPLOYMENT", "I served customers"),
            MarkTopicCoveredCall(topic="unpaid", reason="none_reported"))

        # WHEN the turn is recorded
        actual_result = record(given_state, given_extraction, given_bundle)

        # THEN expect both calls to be applied
        assert [result.ok for result in actual_result.tool_results] == [True, True]
        assert given_state.experiences[0].title == "Shop assistant"
        assert given_state.experiences[0].reported_under_topic_id == "paid_for_someone_else"
        assert given_state.topic_coverage["unpaid"].status == "COVERED"

    def test_records_nothing_on_a_turn_the_extractor_failed(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)
        # AND an extraction the Extractor could not produce, carrying stale tool calls
        given_extraction = fake_extraction(added("Selling tomatoes", SELF), is_error_turn=True)

        # WHEN the turn is recorded
        actual_result = record(given_state, given_extraction, given_bundle)

        # THEN expect nothing to be applied
        assert not actual_result.tool_results
        assert not given_state.experiences

    def test_reports_a_refused_call_without_failing_the_turn(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)
        # AND an extraction that targets an experience that does not exist
        given_extraction = fake_extraction(
            AddResponsibilitiesCall(experience_id="exp_99", responsibilities=["I count the money"]))

        # WHEN the turn is recorded
        actual_result = record(given_state, given_extraction, given_bundle)

        # THEN expect the refusal to be reported rather than raised
        assert actual_result.tool_results[0].ok is False
        assert "exp_99" in actual_result.tool_results[0].error
