# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_state
from app.conversation_flows.state import MarkTopicCoveredCall, TopicStatus
from app.conversation_flows.tools.topics import mark_topic_covered

A_TOPIC = "unpaid"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


class TestMarkTopicCovered:
    """Tests for the tool the Extractor uses when the person rules a topic out outright."""

    @pytest.mark.parametrize("given_reason", ["none_reported", "user_confirmed_complete"])
    def test_marks_the_topic_covered_for_either_allowed_reason(self, given_bundle: FlowBundle, given_reason: str):
        # GIVEN a topic nobody has reported anything for
        given_state = make_state(given_bundle)

        # WHEN the person says there is nothing (more) to add
        actual_result = mark_topic_covered(
            given_state,
            MarkTopicCoveredCall(topic=A_TOPIC, reason=given_reason, note="said so plainly"),
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect the topic to be covered, with the reason and note kept for the trace
        assert actual_result.ok is True
        actual_coverage = given_state.topic_coverage[A_TOPIC]
        assert actual_coverage.status == "COVERED"
        assert actual_coverage.reason == given_reason
        assert actual_coverage.note == "said so plainly"

    def test_leaves_the_note_unset_when_the_extractor_gives_none(self, given_bundle: FlowBundle):
        # GIVEN a topic nobody has reported anything for
        given_state = make_state(given_bundle)

        # WHEN it is marked covered without a note
        mark_topic_covered(
            given_state,
            MarkTopicCoveredCall(topic=A_TOPIC, reason="none_reported"),
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect no note
        assert given_state.topic_coverage[A_TOPIC].note is None

    def test_upgrades_a_partially_covered_topic(self, given_bundle: FlowBundle):
        # GIVEN a topic the person volunteered something for while we were on another one
        given_state = make_state(given_bundle)
        given_state.topic_coverage[A_TOPIC].status = "PARTIAL"

        # WHEN the person then says there is nothing more
        mark_topic_covered(
            given_state,
            MarkTopicCoveredCall(topic=A_TOPIC, reason="user_confirmed_complete"),
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect the topic to be fully covered
        assert given_state.topic_coverage[A_TOPIC].status == "COVERED"

    @pytest.mark.parametrize("given_status", ["COVERED", "EXHAUSTED"])
    def test_never_downgrades_a_topic_that_is_already_done(self, given_bundle: FlowBundle, given_status: TopicStatus):
        # GIVEN a topic the interview has already finished with
        given_state = make_state(given_bundle)
        given_state.topic_coverage[A_TOPIC].status = given_status
        given_state.topic_coverage[A_TOPIC].reason = "already_settled"

        # WHEN the Extractor marks it covered again
        actual_result = mark_topic_covered(
            given_state,
            MarkTopicCoveredCall(topic=A_TOPIC, reason="none_reported"),
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect the call to succeed but leave the stronger status and its reason untouched
        assert actual_result.ok is True
        assert given_state.topic_coverage[A_TOPIC].status == given_status
        assert given_state.topic_coverage[A_TOPIC].reason == "already_settled"

    def test_returns_an_error_for_a_topic_that_is_not_in_the_flow(self, given_bundle: FlowBundle):
        # GIVEN a session running the lite flow
        given_state = make_state(given_bundle)

        # WHEN the Extractor marks a topic the flow does not have
        actual_result = mark_topic_covered(
            given_state,
            MarkTopicCoveredCall(topic="made_up_topic", reason="none_reported"),
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect the call to be refused
        assert actual_result.ok is False
        assert "made_up_topic" in (actual_result.error or "")

    def test_returns_an_error_for_a_reason_the_tool_does_not_allow(self, given_bundle: FlowBundle):
        # GIVEN a session running the lite flow
        given_state = make_state(given_bundle)
        # AND a call that got past the schema with a reason the tool does not accept
        given_call = MarkTopicCoveredCall(topic=A_TOPIC, reason="none_reported")
        given_call.__dict__["reason"] = "ran_out_of_time"

        # WHEN it is executed
        actual_result = mark_topic_covered(
            given_state,
            given_call,
            types=given_bundle.experience_types.config,
            flow=given_bundle.flow.config)

        # THEN expect the call to be refused and the topic left alone
        assert actual_result.ok is False
        assert "ran_out_of_time" in (actual_result.error or "")
        assert given_state.topic_coverage[A_TOPIC].status == "NOT_COVERED"
