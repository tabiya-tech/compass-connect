"""
The third strategy: ``one_experience_at_a_time`` probes each experience as soon as it is named, and
only then loops the topic's "anything else?" question until the person has nothing left to add.

There is no bundled flow for this order, so these tests build one by overriding ``strategy.order``
on the lite flow. That is the point: the order is a spec value, not a code path.
"""
# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import (
    OWN_ACCOUNT_TOPIC,
    PAID_TOPIC,
    SELF,
    ScriptedConversation,
    WAGED,
    added,
    fake_extraction,
    make_bundle,
)



@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    """The lite flow resequenced to probe each experience before asking for the next one."""
    given_lite = make_bundle()
    return make_bundle(strategy={
        **given_lite.flow.config.strategy.model_dump(), "order": "one_experience_at_a_time"})


class TestOneExperienceAtATime:
    """Tests for the strategy that finishes one experience before looking for the next."""

    def test_probes_the_experience_before_asking_what_else_there_was(self, given_bundle: FlowBundle):
        # GIVEN the lite flow resequenced to one experience at a time
        actual = ScriptedConversation(given_bundle)

        # WHEN the person names one job and answers its depth questions
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        for given_answer in ("I stacked shelves", "I counted the till", "I swept up"):
            actual.answer_about_the_current_experience(given_answer, given_answer)

        # THEN expect depth first and the topic's follow-up only once that experience is finished
        assert actual.trace == [
            ("ASK_TOPIC", "opener", PAID_TOPIC),
            ("ASK_DEPTH", "depth_new", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", PAID_TOPIC),
        ]

    def test_keeps_asking_what_else_there_was_while_the_person_keeps_naming_work(self, given_bundle: FlowBundle):
        # GIVEN a topic whose first experience has been probed and followed up
        actual = ScriptedConversation(given_bundle)
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        for given_answer in ("I stacked shelves", "I counted the till", "I swept up"):
            actual.answer_about_the_current_experience(given_answer, given_answer)

        # WHEN the follow-up turns up a second job in the same topic, which is then probed
        actual.answer("I also did security work",
                      fake_extraction(added("Night guard", WAGED, "I watched the gate")))
        for given_answer in ("I locked up", "I wrote the log", "I walked the fence"):
            actual.answer_about_the_current_experience(given_answer, given_answer)

        # THEN expect the second job to be probed too, and the follow-up to come round again
        assert actual.trace[5:] == [
            ("ASK_DEPTH", "depth_new", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", PAID_TOPIC),
        ]

    def test_moves_on_to_the_next_topic_once_the_follow_up_comes_back_dry(self, given_bundle: FlowBundle):
        # GIVEN a topic whose only experience has been probed and followed up
        actual = ScriptedConversation(given_bundle)
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        for given_answer in ("I stacked shelves", "I counted the till", "I swept up"):
            actual.answer_about_the_current_experience(given_answer, given_answer)

        # WHEN the person says there is nothing else in that topic
        actual_directive = actual.answer_with_nothing()

        # THEN expect the next topic
        assert (actual_directive.action, actual_directive.reason) == ("ASK_TOPIC", "topic_unasked")
        assert actual_directive.target.id == OWN_ACCOUNT_TOPIC

    def test_an_exhausted_topic_is_left_behind_without_a_follow_up(self, given_bundle: FlowBundle):
        # GIVEN the first topic, which nobody has anything for
        actual = ScriptedConversation(given_bundle)

        # WHEN the person says so, twice, which is the flow's discovery limit
        actual_retry = actual.answer_with_nothing("I have not done that")
        actual_directive = actual.answer_with_nothing("No, really, I have not")

        # THEN expect one retry, then the interview to move on, with no "anything else?" for an empty topic
        assert (actual_retry.action, actual_retry.target.id) == ("ASK_TOPIC", PAID_TOPIC)
        assert (actual_directive.action, actual_directive.target.id) == ("ASK_TOPIC", OWN_ACCOUNT_TOPIC)
        assert actual.state.topic_coverage[PAID_TOPIC].status == "EXHAUSTED"
        assert actual.state.topic_coverage[PAID_TOPIC].reason == "max_discovery_attempts"

    def test_finishes_every_experience_across_every_topic_before_closing(self, given_bundle: FlowBundle):
        # GIVEN the lite flow resequenced to one experience at a time
        actual = ScriptedConversation(given_bundle)

        # WHEN the person has one job in the first topic, one in the second, and nothing unpaid
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        for given_answer in ("I stacked shelves", "I counted the till", "I swept up"):
            actual.answer_about_the_current_experience(given_answer, given_answer)
        actual.answer_with_nothing()
        actual.answer("I sell tomatoes", fake_extraction(added("Selling tomatoes", SELF, "I sell at the market")))
        for given_answer in ("I buy stock", "I set prices", "I carry crates"):
            actual.answer_about_the_current_experience(given_answer, given_answer)
        actual.answer_with_nothing()
        # AND the unpaid topic, which is always asked, is turned down for both of its discovery attempts
        actual.answer_with_nothing("No unpaid work either")
        actual_directive = actual.answer_with_nothing("Really, none")

        # THEN expect the interview to close with every experience finished
        assert (actual_directive.action, actual_directive.reason) == ("CLOSE", "all_goals_met")
        assert [exp.status for exp in actual.state.experiences] == ["COMPLETE", "COMPLETE"]
        assert actual.plans[-1].experiences_to_link == ["exp_0", "exp_1"]
