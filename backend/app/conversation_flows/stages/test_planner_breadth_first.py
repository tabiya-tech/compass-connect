"""
The same planner, a different flow: ``compass_lite_breadth_first`` collects every kind of work first
and only then goes deep. Nothing in the planner changes between the two — only the YAML does.
"""
# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import (
    BREADTH_FIRST_FLOW_ID,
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
    make_experience,
    make_state,
)
from app.conversation_flows.stages.planner import YamlFlowPlanner
from app.conversation_flows.state import AddResponsibilitiesCall, CurrentTarget


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle(BREADTH_FIRST_FLOW_ID)


def _four_tasks(prefix: str) -> list[str]:
    """As many responsibilities as the flow's ``breadth.tasks_per_experience`` asks for."""
    return [f"{prefix} {index}" for index in range(4)]


def _run_the_breadth_phase(bundle: FlowBundle) -> ScriptedConversation:
    """
    A person who names their current work up front, then one more kind per topic question, each with
    enough tasks for breadth. The Interviewer judges breadth done before the last answer.
    """
    conversation = ScriptedConversation(bundle)

    # Breadth: the broad opener, then the topics that are still open.
    conversation.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF, *_four_tasks("I carry"))))
    conversation.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, *_four_tasks("I served"))))
    conversation.interviewer_says_breadth_is_done()
    conversation.answer("I help at home", fake_extraction(added("Helping at home", UNPAID, *_four_tasks("I cook"))))
    return conversation


def _run_a_full_interview(bundle: FlowBundle) -> ScriptedConversation:
    """The breadth phase above, then depth on every experience."""
    conversation = _run_the_breadth_phase(bundle)

    # Depth: three questions per experience, in the order they were found.
    for _ in range(9):
        conversation.answer_about_the_current_experience("and then this", f"I did task {_}")
    return conversation


class TestTheBreadthFirstGoldenTrace:
    """The directive-by-directive trace of a full compass_lite_breadth_first interview."""

    def test_collects_every_kind_of_work_before_going_deep(self, given_bundle: FlowBundle):
        # GIVEN the breadth-first flow
        # WHEN the whole interview is played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect a broad opener and the open topics first, then depth on every experience in turn
        assert actual.trace == [
            ("ASK_BREADTH", "opener", None),
            ("ASK_TOPIC", "topic_unasked", PAID_TOPIC),
            ("ASK_TOPIC", "topic_unasked", UNPAID_TOPIC),
            ("ASK_DEPTH", "depth_new", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_DEPTH", "depth_sticky", "exp_0"),
            ("ASK_DEPTH", "depth_new", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_DEPTH", "depth_sticky", "exp_1"),
            ("ASK_DEPTH", "depth_new", "exp_2"),
            ("ASK_DEPTH", "depth_sticky", "exp_2"),
            ("ASK_DEPTH", "depth_sticky", "exp_2"),
            ("CLOSE", "all_goals_met", None),
        ]

    def test_the_opener_is_the_flows_own_broad_question_rather_than_the_first_topic(self, given_bundle: FlowBundle):
        # GIVEN the breadth-first flow, whose opener asks a question of its own
        # WHEN the opener is planned
        actual = ScriptedConversation(given_bundle)

        # THEN expect the opener text to be the intro plus that question, and no topic to be targeted
        assert actual.directive.base_text == "\n\n".join(
            [given_bundle.flow.config.opener.intro, given_bundle.flow.config.opener.question])
        assert actual.directive.target is None
        # AND expect no topic to have been counted as asked
        assert all(coverage.attempts == 0 for coverage in actual.state.topic_coverage.values())

    def test_a_topic_the_person_already_answered_is_not_asked_again(self, given_bundle: FlowBundle):
        # GIVEN the breadth-first flow and a person whose opener answer is own-account work
        # WHEN the whole interview is played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect the own-account topic never to be asked, because its policy skips what was answered
        assert OWN_ACCOUNT_TOPIC not in [target for _, _, target in actual.trace]
        # AND expect it to be on record as partly covered by what the person volunteered
        assert actual.state.topic_coverage[OWN_ACCOUNT_TOPIC].status == "PARTIAL"

    def test_every_breadth_question_belongs_to_the_breadth_phase(self, given_bundle: FlowBundle):
        # GIVEN the breadth-first flow
        # WHEN the whole interview is played out
        actual = _run_a_full_interview(given_bundle)

        # THEN expect the phase to move from breadth to depth to closing, and never back
        assert [plan.directive.phase for plan in actual.plans] == ["breadth", "breadth"] + ["depth"] * 9 + ["closing"]

    def test_breadth_ends_when_its_own_question_budget_runs_out(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow allowed only one breadth question, with no early-end conditions
        given_short_breadth_bundle = make_bundle(BREADTH_FIRST_FLOW_ID, breadth={
            **given_bundle.flow.config.breadth.model_dump(), "max_questions": 1, "ends_early_when": []})

        # WHEN the person answers the opener and then the first breadth question
        actual = ScriptedConversation(given_short_breadth_bundle)
        actual.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF, "I carry passengers")))
        actual_directive = actual.answer("I worked in a shop",
                                         fake_extraction(added("Shop assistant", WAGED, "I served customers")))

        # THEN expect breadth to stop after its one question and depth to start, with topics still unasked
        assert actual.trace[1] == ("ASK_TOPIC", "topic_unasked", PAID_TOPIC)
        assert (actual_directive.action, actual_directive.phase) == ("ASK_DEPTH", "depth")
        assert actual.state.topic_coverage[UNPAID_TOPIC].status == "NOT_COVERED"

    def test_breadth_keeps_asking_once_the_topics_run_out(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow that ends breadth only once every topic is asked and every experience has tasks
        given_bundle_tasks_only = make_bundle(BREADTH_FIRST_FLOW_ID, breadth={
            **given_bundle.flow.config.breadth.model_dump(),
            "ends_early_when": ["all_topics_asked", "all_experiences_have_tasks"]})

        # WHEN every topic has been asked but the last experience named still has no tasks
        actual = ScriptedConversation(given_bundle_tasks_only)
        actual.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF, "I carry passengers")))
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        actual_directive = actual.answer("I help at home", fake_extraction(added("Helping at home", UNPAID)))

        # THEN expect an open breadth question rather than a move to depth
        assert (actual_directive.action, actual_directive.reason) == ("ASK_BREADTH", "breadth")
        assert actual_directive.ask_mode == "adapted"
        assert actual_directive.target.kind == "breadth"

    def test_breadth_never_reopens_once_depth_has_started(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow whose breadth phase has ended and whose first depth question is out
        actual = _run_the_breadth_phase(given_bundle)
        assert (actual.directive.action, actual.directive.phase) == ("ASK_DEPTH", "depth")

        # WHEN a later answer names a brand new kind of work with no tasks,
        # which would have held the breadth phase open before it ended
        actual_directive = actual.answer("I also fix bicycles",
                                         fake_extraction(added("Fixing bicycles", SELF)))

        # THEN expect the interview to stay in depth rather than go back to collecting
        assert actual_directive.phase == "depth"
        assert actual_directive.action == "ASK_DEPTH"

    def test_a_breadth_flow_with_no_early_end_conditions_runs_its_whole_budget(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow with no early-end conditions and a two-question breadth budget
        given_bundle_no_conditions = make_bundle(BREADTH_FIRST_FLOW_ID, breadth={
            **given_bundle.flow.config.breadth.model_dump(), "max_questions": 2, "ends_early_when": []})

        # WHEN the person names every kind of work in their first two answers
        actual = ScriptedConversation(given_bundle_no_conditions)
        actual.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF, "I carry passengers")))
        actual.answer("I worked in a shop", fake_extraction(added("Shop assistant", WAGED, "I served customers")))

        # THEN expect breadth to keep going until its budget is spent
        assert [step[0] for step in actual.trace] == ["ASK_BREADTH", "ASK_TOPIC", "ASK_TOPIC"]

    def test_breadth_stays_open_until_every_experience_has_the_configured_number_of_tasks(
            self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow that ends breadth once every experience has enough tasks
        given_bundle_tasks_only = make_bundle(BREADTH_FIRST_FLOW_ID, breadth={
            **given_bundle.flow.config.breadth.model_dump(), "tasks_per_experience": 2,
            "ends_early_when": ["all_experiences_have_tasks"]})
        actual = ScriptedConversation(given_bundle_tasks_only)

        # WHEN the opener answer names work with one task, then the next answer adds a second
        actual_first = actual.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF, "I carry people")))
        actual_second = actual.answer("I also carry goods", fake_extraction(
            AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I carry goods"])))

        # THEN expect breadth to continue after one task and depth to start after two
        assert actual_first.phase == "breadth"
        assert (actual_second.action, actual_second.phase) == ("ASK_DEPTH", "depth")

    def test_agent_done_holds_breadth_open_until_the_interviewer_says_so(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first flow that ends breadth early only on the Interviewer's say-so
        given_bundle_agent_only = make_bundle(BREADTH_FIRST_FLOW_ID, breadth={
            **given_bundle.flow.config.breadth.model_dump(), "ends_early_when": ["agent_done"]})
        actual = ScriptedConversation(given_bundle_agent_only)

        # WHEN the opener is answered without a signal from the Interviewer, then with one
        actual_without_signal = actual.answer("I ride a boda", fake_extraction(added("Boda boda rider", SELF)))
        actual.interviewer_says_breadth_is_done()
        actual_with_signal = actual.answer("Nothing else", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect breadth to stay open until the signal, and depth to start once it comes
        assert actual_without_signal.phase == "breadth"
        assert (actual_with_signal.action, actual_with_signal.phase) == ("ASK_DEPTH", "depth")

    def test_breadth_stays_open_while_no_work_has_been_named_at_all(self, given_bundle: FlowBundle):
        # GIVEN the breadth-first flow
        # WHEN the person's first answer names no work
        actual = ScriptedConversation(given_bundle)
        actual_directive = actual.answer_with_nothing("I have not really worked")

        # THEN expect breadth to carry on asking the topics rather than close for lack of anything to probe
        assert (actual_directive.action, actual_directive.phase) == ("ASK_TOPIC", "breadth")


class TestBreadthNeverReopens:
    """Once depth has started, breadth stays over, whatever phase a later directive is in."""

    def test_moving_on_to_depth_marks_breadth_as_completed(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first interview whose breadth phase has ended
        given_state = make_state(given_bundle, phase="breadth",
                                 experiences=[make_experience("Boda boda rider", SELF,
                                                              responsibilities=_four_tasks("I ride"))],
                                 current_target=CurrentTarget(kind="breadth"))
        for topic_id in (PAID_TOPIC, OWN_ACCOUNT_TOPIC, UNPAID_TOPIC):
            given_state.topic_coverage[topic_id].status = "COVERED"
        given_state.experiences[0].questions_and_answers.append(("q", "a"))
        given_state.turn_tracking.interviewer_breadth_done = True

        # WHEN the next move is planned
        actual = YamlFlowPlanner(given_bundle).plan_turn(state_before=given_state.snapshot(), state_after=given_state,
                                                         extraction=fake_extraction(intent="NO_MORE_INFO"),
                                                         user_message="that is all")

        # THEN expect depth, with breadth on record as completed
        assert actual.directive.action == "ASK_DEPTH"
        assert given_state.turn_tracking.breadth_completed is True

    def test_a_discovery_directive_after_depth_does_not_reopen_breadth(self, given_bundle: FlowBundle):
        # GIVEN a breadth-first interview that has gone deep and was then sent back to discovery by a reserved topic
        given_state = make_state(given_bundle, phase="discovery", questions_used=3,
                                 experiences=[make_experience("Shop assistant", WAGED)],
                                 current_target=CurrentTarget(kind="topic", id=UNPAID_TOPIC))
        given_state.turn_tracking.breadth_completed = True
        for topic_id in (PAID_TOPIC, OWN_ACCOUNT_TOPIC, UNPAID_TOPIC):
            given_state.topic_coverage[topic_id].status = "COVERED"

        # WHEN the next move is planned, with an experience that has no tasks yet
        actual = YamlFlowPlanner(given_bundle).plan_turn(state_before=given_state.snapshot(), state_after=given_state,
                                                         extraction=fake_extraction(intent="NO_MORE_INFO"),
                                                         user_message="nothing else")

        # THEN expect depth rather than another breadth question
        assert actual.directive.action == "ASK_DEPTH"
