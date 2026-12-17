"""
The golden directive trace for ``compass_lite``: one scripted interview, opener to close, with no LLM.

PR 5 extends this trace with real conversations. If a planner change moves a directive, it shows up
here first, as a readable diff of what the interview would have asked.
"""
# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import (
    OWN_ACCOUNT_TOPIC,
    PAID_TOPIC,
    SELF,
    ScriptedConversation,
    UNPAID,
    UNPAID_TOPIC,
    WAGED,
    added,
    fake_extraction,
    make_bundle,
)



@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _run_a_full_interview(bundle: FlowBundle) -> ScriptedConversation:
    """A person who reports one experience per topic and answers every depth question."""
    conversation = ScriptedConversation(bundle)

    # Paid work for someone else.
    conversation.answer("I worked in a shop",
                        fake_extraction(added("Shop assistant", WAGED, "I served customers")))
    conversation.answer_with_nothing()
    conversation.answer_about_the_current_experience("I stacked the shelves", "I stack the shelves")
    conversation.answer_about_the_current_experience("I counted the till", "I count the till")
    conversation.answer_about_the_current_experience("I swept up", "I sweep the floor")

    # Work on your own account.
    conversation.answer("I sell tomatoes",
                        fake_extraction(added("Selling tomatoes", SELF, "I sell tomatoes at the market")))
    conversation.answer_with_nothing()
    conversation.answer_about_the_current_experience("I buy stock early", "I buy stock at dawn")
    conversation.answer_about_the_current_experience("I set the prices", "I set the prices")
    conversation.answer_about_the_current_experience("I carry the crates", "I carry the crates")

    # Unpaid work.
    conversation.answer("I look after my little brother",
                        fake_extraction(added("Caring for my brother", UNPAID, "I cook for him")))
    conversation.answer_with_nothing()
    conversation.answer_about_the_current_experience("I help with homework", "I help with his homework")
    conversation.answer_about_the_current_experience("I wash his clothes", "I wash his clothes")
    conversation.answer_about_the_current_experience("I walk him to school", "I walk him to school")
    return conversation


class TestTheLiteFlowGoldenTrace:
    """The directive-by-directive trace of a full compass_lite interview."""

    def test_walks_each_topic_through_follow_up_and_depth_before_closing(self, given_bundle: FlowBundle):
        # GIVEN the lite flow and a person with one experience per topic
        # WHEN the whole interview is played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect each topic to be asked, followed up once, then probed three times, and the interview to close
        assert actual.trace == [
            ("ASK_TOPIC", "opener", PAID_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", PAID_TOPIC),
            ("ASK_DEPTH", "depth_new", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_TOPIC", "topic_unasked", OWN_ACCOUNT_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", OWN_ACCOUNT_TOPIC),
            ("ASK_DEPTH", "depth_new", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_TOPIC", "topic_unasked", UNPAID_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", UNPAID_TOPIC),
            ("ASK_DEPTH", "depth_new", "exp_2"),
            ("ASK_DEPTH", "depth_sticky", "exp_2"),
            ("ASK_DEPTH", "depth_sticky", "exp_2"),
            ("CLOSE", "all_goals_met", None),
        ]

    def test_ends_with_every_experience_complete_and_every_topic_covered(self, given_bundle: FlowBundle):
        # GIVEN a full interview
        # WHEN it has been played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect three finished experiences, each with its three depth answers recorded
        assert [exp.status for exp in actual.state.experiences] == ["COMPLETE"] * 3
        assert [exp.depth_ended_by for exp in actual.state.experiences] == ["questions_per_experience"] * 3
        assert [len(exp.responsibilities) for exp in actual.state.experiences] == [4, 4, 4]
        # AND expect every topic to be covered
        assert [coverage.status for coverage in actual.state.topic_coverage.values()] == ["COVERED"] * 3
        # AND expect the interview to end because it met its goals, within budget
        assert actual.plans[-1].finish_reason == "all_goals_met"
        # AND expect the opener not to have cost a question: fourteen questions for three topics
        assert actual.state.turn_tracking.questions_used == 14

    def test_the_anything_else_question_is_asked_only_once_per_topic(self, given_bundle: FlowBundle):
        # GIVEN a topic whose "anything else?" question turned up a second job
        actual = ScriptedConversation(given_bundle)
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        actual.answer("I also did security work",
                      fake_extraction(added("Night guard", WAGED, "I watched the gate")))

        # WHEN both jobs have been probed to the end
        for _ in range(6):
            actual.answer_about_the_current_experience("and then this", f"I did task {_}")

        # THEN expect the interview to move to the next topic rather than ask "anything else?" again,
        # because by_topic asks it once however much it turns up
        assert [step for step in actual.trace if step[0] == "ASK_TOPIC_FOLLOW_UP"] == [
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", PAID_TOPIC)]
        assert actual.trace[-1] == ("ASK_TOPIC", "topic_unasked", OWN_ACCOUNT_TOPIC)

    def test_closing_hands_every_experience_to_the_skill_linker(self, given_bundle: FlowBundle):
        # GIVEN a full interview
        # WHEN it has been played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect every experience to be handed over for skill linking by the end
        assert actual.plans[-1].experiences_to_link == ["exp_0", "exp_1", "exp_2"]

    def test_an_experience_is_handed_over_as_soon_as_it_is_complete(self, given_bundle: FlowBundle):
        # GIVEN a full interview
        # WHEN it has been played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect the first experience to be offered for linking on the turn it completed,
        # which is the turn whose directive moved on to the second topic
        assert actual.plans[4].experiences_to_link == ["exp_0"]
        assert actual.trace[5] == ("ASK_TOPIC", "topic_unasked", OWN_ACCOUNT_TOPIC)
        # AND expect nothing to be offered before that
        assert [plan.experiences_to_link for plan in actual.plans[:4]] == [[], [], [], []]


class TestTheFlowSpecDrivesTheTrace:
    """The ticket's acceptance criterion: changing the spec changes the interview, with no code change."""

    def test_removing_a_topic_removes_it_from_the_interview(self, given_bundle: FlowBundle):
        # GIVEN the lite flow with the unpaid-work topic taken out of the spec
        given_two_topic_bundle = make_bundle(topics=given_bundle.flow.config.topics[:2])

        # WHEN the same interview is played out
        actual = _run_a_full_interview(given_two_topic_bundle)

        # THEN expect the unpaid topic never to be asked
        assert UNPAID_TOPIC not in [target for _, _, target in actual.trace]
        # AND expect the other two topics to run exactly as before
        assert [action for action, _, _ in actual.trace[:10]] == [
            "ASK_TOPIC", "ASK_TOPIC_FOLLOW_UP", "ASK_DEPTH", "ASK_DEPTH", "ASK_DEPTH",
            "ASK_TOPIC", "ASK_TOPIC_FOLLOW_UP", "ASK_DEPTH", "ASK_DEPTH", "ASK_DEPTH"]

    def test_a_smaller_question_budget_closes_the_interview_early(self, given_bundle: FlowBundle):
        # GIVEN the lite flow cut down to five questions
        given_small_budget_bundle = make_bundle(strategy={
            **given_bundle.flow.config.strategy.model_dump(), "max_questions": 5})

        # WHEN the same interview is played out
        actual = _run_a_full_interview(given_small_budget_bundle)

        # THEN expect it to close as soon as the budget runs out, rather than when its goals are met
        assert actual.trace[-1] == ("CLOSE", "budget_reached", None)
        assert actual.plans[-1].finish_reason == "budget_reached"
        # AND expect exactly five questions to have been asked after the opener
        assert actual.state.turn_tracking.questions_used == 5
        assert len([step for step in actual.trace if step[0] != "CLOSE"]) == 6

    def test_a_flow_without_a_follow_up_goes_straight_from_the_topic_to_depth(self, given_bundle: FlowBundle):
        # GIVEN the lite flow with its "anything else?" question removed
        given_no_follow_up_bundle = make_bundle(strategy={
            **given_bundle.flow.config.strategy.model_dump(), "topic_follow_up": None})

        # WHEN the first topic is answered
        actual = ScriptedConversation(given_no_follow_up_bundle)
        actual_directive = actual.answer("I worked in a shop",
                                         fake_extraction(added("Shop assistant", WAGED, "I served customers")))

        # THEN expect depth to start straight away
        assert (actual_directive.action, actual_directive.reason) == ("ASK_DEPTH", "depth_new")

    def test_a_flow_without_a_depth_phase_only_walks_the_topics(self):
        # GIVEN the lite flow with its depth phase removed
        given_no_depth_bundle = make_bundle(depth=None)

        # WHEN a person reports one experience per topic, with nothing to add each time
        actual = ScriptedConversation(given_no_depth_bundle)
        for given_title, given_type in (("Shop assistant", WAGED),
                                        ("Selling tomatoes", SELF),
                                        ("Caring for my brother", UNPAID)):
            actual.answer(f"I did this: {given_title}", fake_extraction(added(given_title, given_type, "I did a task")))
            actual.answer_with_nothing()

        # THEN expect only topic questions and their follow-ups, then a close
        assert actual.trace == [
            ("ASK_TOPIC", "opener", PAID_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", PAID_TOPIC),
            ("ASK_TOPIC", "topic_unasked", OWN_ACCOUNT_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", OWN_ACCOUNT_TOPIC),
            ("ASK_TOPIC", "topic_unasked", UNPAID_TOPIC),
            ("ASK_TOPIC_FOLLOW_UP", "topic_follow_up", UNPAID_TOPIC),
            ("CLOSE", "all_goals_met", None),
        ]
        # AND expect no experience to be probed for depth
        assert all(exp.depth_questions_asked == 0 for exp in actual.state.experiences)
