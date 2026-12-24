"""
Unit tests for each step of the planner's turn pipeline, exercised one at a time.

The scripted-conversation files cover how the steps add up over a whole interview; these cover what
each step does on its own, and the edge cases a natural conversation does not reach.
"""
# pylint: disable=missing-function-docstring  # test names describe each test
# pylint: disable=too-many-lines  # one file per unit under test: this one covers the whole planner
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
from app.conversation_flows.stages.planner import PLANNER_REASONS, YamlFlowPlanner
from app.conversation_flows.stages.planner.diff import compute_diff
from app.conversation_flows.stages.record import record
from app.conversation_flows.state import (
    AddResponsibilitiesCall,
    CurrentTarget,
    ConversationFlowState,
    MarkTopicCoveredCall,
    PlanResult,
    UpdateExperienceCall,
)



@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _plan(bundle: FlowBundle, state: ConversationFlowState, extraction=None, message: str = "an answer") -> PlanResult:
    """One whole turn: snapshot the ledger, record what the Extractor read, then plan the next move."""
    extraction = extraction or fake_extraction(intent="NO_MORE_INFO")
    state_before = state.snapshot()
    record(state, extraction, bundle)
    return YamlFlowPlanner(bundle).plan_turn(state_before=state_before, state_after=state,
                                             extraction=extraction, user_message=message)


class TestPlanOpener:
    """Tests for turn 0, which does not use the question budget."""

    def test_asks_the_first_topic_after_the_intro(self, given_bundle: FlowBundle):
        # GIVEN a flow whose opener leads into its first topic
        given_state = make_state(given_bundle, last_assistant_message=None)

        # WHEN the opener is planned
        actual = YamlFlowPlanner(given_bundle).plan_opener(given_state)

        # THEN expect the intro and the first topic's question, in the opener's own ask mode
        assert actual.action == "ASK_TOPIC"
        assert actual.ask_mode == given_bundle.flow.config.opener.ask_mode
        assert actual.base_text == "\n\n".join(
            [given_bundle.flow.config.opener.intro, given_bundle.flow.config.topics[0].question])
        assert actual.phase == "opener"
        assert actual.reason == "opener"
        # AND expect the first topic to be on record as asked once, without costing a question
        assert actual.target == CurrentTarget(kind="topic", id=PAID_TOPIC)
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 1
        assert given_state.turn_tracking.questions_used == 0
        assert given_state.turn_tracking.current_target == actual.target

    def test_sends_the_opener_verbatim_when_the_flow_asks_for_fixed_text(self, given_bundle: FlowBundle):
        # GIVEN a flow whose opener is sent word for word
        given_fixed_bundle = make_bundle(opener={
            **given_bundle.flow.config.opener.model_dump(), "ask_mode": "fixed"})
        given_state = make_state(given_fixed_bundle, last_assistant_message=None)

        # WHEN the opener is planned
        actual = YamlFlowPlanner(given_fixed_bundle).plan_opener(given_state)

        # THEN expect the Interviewer to be skipped
        assert actual.ask_mode == "fixed"

    def test_an_opener_without_an_intro_is_just_the_question(self, given_bundle: FlowBundle):
        # GIVEN a flow whose opener has no intro
        given_bare_bundle = make_bundle(opener={
            **given_bundle.flow.config.opener.model_dump(), "intro": None})
        given_state = make_state(given_bare_bundle, last_assistant_message=None)

        # WHEN the opener is planned
        actual = YamlFlowPlanner(given_bare_bundle).plan_opener(given_state)

        # THEN expect the first topic's question on its own
        assert actual.base_text == given_bare_bundle.flow.config.topics[0].question

    def test_a_broad_opener_targets_no_topic_and_counts_no_attempt(self):
        # GIVEN a flow whose opener asks a broad question of its own
        given_bundle = make_bundle(BREADTH_FIRST_FLOW_ID)
        given_state = make_state(given_bundle, last_assistant_message=None)

        # WHEN the opener is planned
        actual = YamlFlowPlanner(given_bundle).plan_opener(given_state)

        # THEN expect a breadth question against no topic, with no topic counted as asked
        assert actual.action == "ASK_BREADTH"
        assert actual.target is None
        assert given_state.turn_tracking.current_target is None
        assert all(coverage.attempts == 0 for coverage in given_state.topic_coverage.values())

    def test_a_broad_opener_on_a_flow_without_breadth_still_asks_a_topic(self):
        # GIVEN a by-topic flow whose opener asks a broad question instead of the first topic
        given_broad_bundle = make_bundle(opener={
            "ask_mode": "adapted", "intro": "Tell me about your work.",
            "ask_first_topic": False, "question": "What do you do now?"})
        given_state = make_state(given_broad_bundle, last_assistant_message=None)

        # WHEN the opener is planned
        actual = YamlFlowPlanner(given_broad_bundle).plan_opener(given_state)

        # THEN expect it to be treated as a topic question, since the flow has no breadth phase
        assert actual.action == "ASK_TOPIC"
        assert actual.base_text == "Tell me about your work.\n\nWhat do you do now?"


class TestComputeDiff:
    """Tests for what the planner reads out of the before/after ledger comparison."""

    def test_sees_a_new_experience_and_the_tasks_it_arrived_with(self, given_bundle: FlowBundle):
        # GIVEN an interview on the first topic
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_before = given_state.snapshot()
        # AND an experience recorded this turn
        given_state.experiences.append(make_experience("Shop assistant", WAGED, responsibilities=["I served customers"]))
        given_state.experiences[0].experience_id = "exp_0"

        # WHEN the turn is diffed
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect the new experience and its tasks, and the question to count as addressed
        assert actual.experiences_added == ["exp_0"]
        assert not actual.experiences_updated
        assert actual.tasks_added_by_exp == {"exp_0": ["I served customers"]}
        assert actual.addressed_current_target is True

    def test_sees_a_retitled_experience_as_an_update(self, given_bundle: FlowBundle):
        # GIVEN an experience already in the ledger
        given_state = make_state(given_bundle, experiences=[make_experience("Helping out", "UNKNOWN")])
        given_before = given_state.snapshot()
        # AND a turn that corrected its title and type
        given_state.experiences[0].title = "Shop assistant"
        given_state.experiences[0].experience_type = WAGED

        # WHEN the turn is diffed
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect it to count as updated, with no new tasks
        assert actual.experiences_updated == ["exp_0"]
        assert not actual.tasks_added_by_exp

    def test_sees_a_topic_the_person_volunteered_while_we_were_asking_about_another(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work for someone else
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_before = given_state.snapshot()
        # AND an answer that reported own-account work instead
        given_state.experiences.append(make_experience("Selling tomatoes", SELF))
        given_state.experiences[0].experience_id = "exp_0"

        # WHEN the turn is diffed
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect the other topic to be flagged as touched in passing
        assert actual.topics_touched_indirectly == [OWN_ACCOUNT_TOPIC]

    def test_a_turn_that_changed_nothing_shows_an_unaddressed_question(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_before = given_state.snapshot()

        # WHEN nothing was recorded
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect an empty diff with the question unanswered
        assert not actual.experiences_added
        assert actual.addressed_current_target is False

    def test_a_turn_with_no_question_behind_it_counts_a_new_experience_as_an_answer(self, given_bundle: FlowBundle):
        # GIVEN an interview that is not waiting on any particular question
        given_state = make_state(given_bundle, current_target=None)
        given_before = given_state.snapshot()
        # AND a turn that reported an experience anyway
        given_state.experiences.append(make_experience("Selling tomatoes", SELF))
        given_state.experiences[0].experience_id = "exp_0"

        # WHEN the turn is diffed
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect it to count as addressed
        assert actual.addressed_current_target is True


class TestSettleTopicCoverage:
    """Tests for how a topic's status moves as the interview asks about it."""

    def test_a_topic_that_was_answered_becomes_covered(self, given_bundle: FlowBundle):
        # GIVEN an interview that asked about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person names a job
        _plan(given_bundle, given_state, fake_extraction(added("Shop assistant", WAGED)))

        # THEN expect the topic to be covered
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered"

    def test_a_topic_asked_once_gets_its_retry_after_a_non_answer(self, given_bundle: FlowBundle):
        # GIVEN an interview that has asked about paid work once, as the opener does, with a limit of two
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1

        # WHEN the person answers with nothing
        actual = _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the topic to be asked a second time, and that second asking to be counted
        assert given_state.topic_coverage[PAID_TOPIC].status == "NOT_COVERED"
        assert (actual.directive.action, actual.directive.target.id) == ("ASK_TOPIC", PAID_TOPIC)
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 2

    def test_a_topic_asked_up_to_its_limit_is_exhausted_by_a_non_answer(self, given_bundle: FlowBundle):
        # GIVEN an interview that has asked about paid work twice, which is this topic's limit
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 2

        # WHEN the person answers with nothing again
        _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the topic to be exhausted, without counting an attempt it never got
        assert given_state.topic_coverage[PAID_TOPIC].status == "EXHAUSTED"
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 2

    def test_a_limit_of_one_allows_no_retry(self, given_bundle: FlowBundle):
        # GIVEN a topic allowed a single discovery attempt, asked once
        given_strict_bundle = make_bundle(topics=[
            {**given_bundle.flow.config.topics[0].model_dump(), "max_discovery_attempts": 1},
            *[topic.model_dump() for topic in given_bundle.flow.config.topics[1:]]])
        given_state = make_state(given_strict_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1

        # WHEN the person answers with nothing
        _plan(given_strict_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the topic to be exhausted
        assert given_state.topic_coverage[PAID_TOPIC].status == "EXHAUSTED"

    def test_a_topic_runs_out_of_attempts_only_at_its_own_limit(self, given_bundle: FlowBundle):
        # GIVEN a topic allowed three discovery attempts
        given_patient_bundle = make_bundle(topics=[
            {**given_bundle.flow.config.topics[0].model_dump(), "max_discovery_attempts": 3},
            *[topic.model_dump() for topic in given_bundle.flow.config.topics[1:]]])
        given_state = make_state(given_patient_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person answers with nothing
        _plan(given_patient_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect it still to be open for another try
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 1
        assert given_state.topic_coverage[PAID_TOPIC].status == "NOT_COVERED"

    def test_a_topic_volunteered_in_passing_becomes_partly_covered(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person reports own-account work instead
        _plan(given_bundle, given_state, fake_extraction(added("Selling tomatoes", SELF)))

        # THEN expect the volunteered topic to be partly covered rather than fully
        assert given_state.topic_coverage[OWN_ACCOUNT_TOPIC].status == "PARTIAL"
        assert given_state.topic_coverage[OWN_ACCOUNT_TOPIC].reason == "volunteered_while_on_another_topic"

    def test_other_work_does_not_settle_the_topic_that_was_asked_about(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person reports only own-account work
        _plan(given_bundle, given_state, fake_extraction(added("Selling tomatoes", SELF)))

        # THEN expect paid work to stay open, with the answer counted as an attempt
        assert given_state.topic_coverage[PAID_TOPIC].status != "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 1

    def test_work_of_a_type_not_yet_known_settles_the_topic_that_was_asked_about(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person reports work the Extractor could not type yet
        _plan(given_bundle, given_state, fake_extraction(added("Helping at the market", "UNKNOWN")))

        # THEN expect the topic to count as answered
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"

    def test_an_answer_to_the_broad_opener_touches_every_topic_it_fits(self):
        # GIVEN a breadth-first interview that has just asked its broad opener, which names no topic
        given_breadth_bundle = make_bundle(BREADTH_FIRST_FLOW_ID)
        given_state = make_state(given_breadth_bundle, phase="opener", current_target=None)

        # WHEN the person reports paid work
        _plan(given_breadth_bundle, given_state, fake_extraction(added("Shop assistant", WAGED)))

        # THEN expect the paid-work topic to be partly covered, so it is not asked again from scratch
        assert given_state.topic_coverage[PAID_TOPIC].status == "PARTIAL"

    def test_a_clarified_type_touches_the_topic_it_belongs_to(self, given_bundle: FlowBundle):
        # GIVEN an experience of unknown type that the interview has just asked about
        given_state = make_state(given_bundle,
                                 experiences=[make_experience("Helping at the market", "UNKNOWN")],
                                 current_target=CurrentTarget(kind="unknown_type", id="exp_0"))

        # WHEN the person's answer shows it was own-account work
        _plan(given_bundle, given_state, fake_extraction(
            UpdateExperienceCall(experience_id="exp_0", experience_type=SELF)))

        # THEN expect the own-account topic to be partly covered, as if the work had been reported that way
        assert given_state.topic_coverage[OWN_ACCOUNT_TOPIC].status == "PARTIAL"

    def test_an_experience_at_the_task_target_completes_after_a_broad_opener(self, given_bundle: FlowBundle):
        # GIVEN a flow that completes an experience once it has two responsibilities
        given_target_bundle = make_bundle(depth={**given_bundle.flow.config.depth.model_dump(), "task_target": 2})
        # AND an interview that has just asked a broad opener, which names no target
        given_state = make_state(given_target_bundle, phase="opener", current_target=None)

        # WHEN the person reports work with two responsibilities
        _plan(given_target_bundle, given_state, fake_extraction(
            added("Selling tomatoes", SELF, "I sell tomatoes", "I count the money")))

        # THEN expect the experience to be complete already
        assert given_state.experiences[0].status == "COMPLETE"
        assert given_state.experiences[0].depth_ended_by == "task_target"

    def test_the_extractors_covered_mark_settles_the_topic_it_was_asked_about(self, given_bundle: FlowBundle):
        # GIVEN an interview asking about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        # AND an answer the Extractor read as ruling the topic out
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        _plan(given_bundle, given_state, fake_extraction(intent="RULED_OUT_TOPIC"))

        # THEN expect no extra attempt to be counted against it
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 0

    def test_a_follow_up_that_turns_up_nothing_is_not_asked_again(self, given_bundle: FlowBundle):
        # GIVEN an interview that has just asked a topic's "anything else?" question
        given_state = make_state(given_bundle,
                                 current_target=CurrentTarget(kind="topic_follow_up", id=PAID_TOPIC))

        # WHEN the person has nothing to add
        _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the follow-up to be marked as asked and dry
        actual_coverage = given_state.topic_coverage[PAID_TOPIC]
        assert actual_coverage.follow_up_asked is True
        assert actual_coverage.follow_up_count == 1
        assert actual_coverage.follow_up_dry is True

    def test_a_follow_up_about_a_topic_the_flow_dropped_is_ignored(self, given_bundle: FlowBundle):
        # GIVEN an interview whose previous question was about a topic no longer in the flow
        given_state = make_state(given_bundle,
                                 current_target=CurrentTarget(kind="topic_follow_up", id="a_dropped_topic"))

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the turn to carry on rather than fail
        assert actual.directive.action == "ASK_TOPIC"

    def test_a_topic_question_about_a_topic_the_flow_dropped_is_ignored(self, given_bundle: FlowBundle):
        # GIVEN an interview whose previous question was about a topic no longer in the flow
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id="a_dropped_topic"))

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the turn to carry on rather than fail
        assert actual.directive.action == "ASK_TOPIC"


class TestSettleQuestionsAndAnswers:
    """Tests for the Q&A history the skill linker later reads."""

    def test_records_the_exchange_against_every_experience_the_turn_touched(self, given_bundle: FlowBundle):
        # GIVEN an interview whose last question was about paid work
        given_state = make_state(given_bundle,
                                 current_target=CurrentTarget(kind="topic", id=PAID_TOPIC),
                                 last_assistant_message="What work have you done for pay?")

        # WHEN the person names a job
        _plan(given_bundle, given_state, fake_extraction(added("Shop assistant", WAGED)),
              message="I worked in a shop")

        # THEN expect the question and the answer to be kept against the experience
        assert given_state.experiences[0].questions_and_answers == [
            ("What work have you done for pay?", "I worked in a shop")]

    def test_records_the_exchange_against_the_experience_that_was_asked_about(self, given_bundle: FlowBundle):
        # GIVEN an interview probing one experience
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"),
            last_assistant_message="What did a day there look like?")

        # WHEN the person answers without the Extractor recording anything
        _plan(given_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"), message="It was busy")

        # THEN expect the exchange to be kept anyway, because it is about that experience
        assert given_state.experiences[0].questions_and_answers == [
            ("What did a day there look like?", "It was busy")]

    def test_keeps_the_exchange_on_the_experience_that_survives_a_merge(self, given_bundle: FlowBundle):
        # GIVEN a depth question about the second of two experiences
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC),
                         make_experience("Working at the shop", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_1"),
            last_assistant_message="What did you do at the shop?")

        # WHEN the person says it is the same job, and it is merged into the first without other changes
        _plan(given_bundle, given_state, fake_extraction(UpdateExperienceCall(experience_id="exp_1", merge_into_id="exp_0")),
              message="That is the same job as the shop assistant one")

        # THEN expect the exchange on the surviving experience, once
        assert given_state.experiences[0].questions_and_answers == [
            ("What did you do at the shop?", "That is the same job as the shop assistant one")]

    def test_records_nothing_on_the_turn_after_the_opener_has_not_been_sent(self, given_bundle: FlowBundle):
        # GIVEN an interview that has not yet asked anything
        given_state = make_state(given_bundle, last_assistant_message=None)

        # WHEN a job is reported anyway
        _plan(given_bundle, given_state, fake_extraction(added("Shop assistant", WAGED)),
              message="I worked in a shop")

        # THEN expect no exchange to be recorded, because there was no question
        assert given_state.experiences[0].questions_and_answers == []

    def test_an_experience_merged_away_during_the_turn_is_skipped(self, given_bundle: FlowBundle):
        # GIVEN two experiences, the second of which was being probed
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Selling at the market", SELF),
                         make_experience("Market stall", SELF)],
            current_target=CurrentTarget(kind="experience", id="exp_1"),
            last_assistant_message="What did you do at the stall?")
        given_before = given_state.snapshot()
        # AND a turn that merged it into the first
        from app.conversation_flows.tools.experiences import update_experience  # pylint: disable=import-outside-toplevel
        update_experience(given_state, UpdateExperienceCall(experience_id="exp_1", merge_into_id="exp_0"),
                          types=given_bundle.experience_types.config, flow=given_bundle.flow.config)

        # WHEN the turn is planned
        YamlFlowPlanner(given_bundle).plan_turn(state_before=given_before, state_after=given_state,
                                                extraction=fake_extraction(), user_message="They are the same thing")

        # THEN expect the turn to carry on, with nothing recorded against the experience that is gone
        assert [exp.experience_id for exp in given_state.experiences] == ["exp_0"]


class TestTopicAnsweredByAnExistingExperience:
    """Tests for an answer that changes an experience already in the ledger rather than adding one."""

    def test_resolving_an_unknown_experience_into_the_topic_answers_it(self, given_bundle: FlowBundle):
        # GIVEN an UNKNOWN experience already in the ledger, and the paid-work question just asked
        given_state = make_state(given_bundle,
                                 experiences=[make_experience("Shop work", "UNKNOWN", unknown_type_clarified=True)],
                                 current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1

        # WHEN the answer restates it as paid work, which merges into the existing experience
        _plan(given_bundle, given_state, fake_extraction(added("Shop work", WAGED, "I served customers")))

        # THEN expect the topic to be answered, not counted as a miss
        assert [exp.experience_id for exp in given_state.experiences] == ["exp_0"]
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered"

    def test_new_tasks_on_an_experience_of_another_kind_do_not_answer_it(self, given_bundle: FlowBundle):
        # GIVEN an own-account experience in the ledger, and the paid-work question asked for the last time
        given_state = make_state(given_bundle,
                                 experiences=[make_experience("Selling tomatoes", SELF)],
                                 current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 2

        # WHEN the answer only adds a task to the own-account work
        _plan(given_bundle, given_state, fake_extraction(
            AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I sell onions too"])))

        # THEN expect the topic to be exhausted rather than answered
        assert given_state.topic_coverage[PAID_TOPIC].status == "EXHAUSTED"


class TestProvisionalTopicCoverage:
    """Tests for a topic answered by an experience whose type is not known yet."""

    @staticmethod
    def _given_a_provisional_answer(bundle: FlowBundle) -> ConversationFlowState:
        """The paid-work question answered with an UNKNOWN experience, and the clarification question out."""
        given_state = make_state(bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1
        actual = _plan(bundle, given_state, fake_extraction(added("Helping at the stall", "UNKNOWN")))
        assert actual.directive.action == "CLARIFY_TYPE"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered_provisionally"
        return given_state

    def test_a_clarification_into_another_kind_of_work_reopens_the_topic(self, given_bundle: FlowBundle):
        # GIVEN the paid-work topic answered provisionally by an UNKNOWN experience
        given_state = self._given_a_provisional_answer(given_bundle)

        # WHEN the clarification shows it was the person's own business
        actual = _plan(given_bundle, given_state,
                       fake_extraction(UpdateExperienceCall(experience_id="exp_0", experience_type=SELF)))

        # THEN expect the paid-work topic to be open again and asked a second time
        assert given_state.topic_coverage[PAID_TOPIC].status == "NOT_COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "reopened_after_clarification"
        assert (actual.directive.action, actual.directive.target.id) == ("ASK_TOPIC", PAID_TOPIC)
        assert given_state.topic_coverage[PAID_TOPIC].attempts == 2

    def test_a_clarification_into_the_topics_kind_of_work_confirms_it(self, given_bundle: FlowBundle):
        # GIVEN the paid-work topic answered provisionally by an UNKNOWN experience
        given_state = self._given_a_provisional_answer(given_bundle)

        # WHEN the clarification shows it was paid work
        _plan(given_bundle, given_state, fake_extraction(UpdateExperienceCall(experience_id="exp_0", experience_type=WAGED)))

        # THEN expect the topic to stay covered, now for certain
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered"

    def test_a_clarification_that_settles_nothing_keeps_the_topic_covered(self, given_bundle: FlowBundle):
        # GIVEN the paid-work topic answered provisionally by an UNKNOWN experience
        given_state = self._given_a_provisional_answer(given_bundle)

        # WHEN the clarification answer is vague
        _plan(given_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"))

        # THEN expect the topic to stay covered, provisionally
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered_provisionally"

    def test_other_paid_work_in_the_ledger_keeps_the_topic_covered(self, given_bundle: FlowBundle):
        # GIVEN the paid-work topic answered provisionally, and a paid job reported since
        given_state = self._given_a_provisional_answer(given_bundle)
        given_state.experiences.append(make_experience("Shop assistant", WAGED))
        given_state.experiences[-1].experience_id = "exp_9"

        # WHEN the clarification shows the first experience was the person's own business
        _plan(given_bundle, given_state, fake_extraction(UpdateExperienceCall(experience_id="exp_0", experience_type=SELF)))

        # THEN expect the topic to stay covered, by the paid job
        assert given_state.topic_coverage[PAID_TOPIC].status == "COVERED"
        assert given_state.topic_coverage[PAID_TOPIC].reason == "answered"


class TestSettleUnknownType:
    """Tests for the one-shot question that resolves an experience of unknown type."""

    def test_asks_once_when_an_experience_has_no_type(self, given_bundle: FlowBundle):
        # GIVEN an experience whose type the Extractor could not pin down
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Helping at my uncle's farm", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect a clarification, phrased by the Interviewer with the flow's own guidance
        assert actual.directive.action == "CLARIFY_TYPE"
        assert actual.directive.reason == "clarify_unknown"
        assert actual.directive.ask_mode == "adapted"
        assert actual.directive.target == CurrentTarget(kind="unknown_type", id="exp_0")
        assert actual.directive.target_experience_id == "exp_0"
        assert actual.directive.guidance_override == \
            given_bundle.flow.config.strategy.clarify_unknown_type.guidance

    def test_does_not_ask_again_whatever_the_answer_was(self, given_bundle: FlowBundle):
        # GIVEN an experience that was just asked about and is still of unknown type
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Helping at my uncle's farm", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="unknown_type", id="exp_0"))

        # WHEN the person's answer still does not settle it
        actual = _plan(given_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"))

        # THEN expect the clarification to be marked done and the interview to move on
        assert given_state.experiences[0].unknown_type_clarified is True
        assert actual.directive.action != "CLARIFY_TYPE"

    def test_is_skipped_when_the_flow_turns_it_off(self, given_bundle: FlowBundle):
        # GIVEN a flow that does not clarify unknown types
        given_no_clarify_bundle = make_bundle(strategy={
            **given_bundle.flow.config.strategy.model_dump(),
            "clarify_unknown_type": {"enabled": False}})
        given_state = make_state(
            given_no_clarify_bundle,
            experiences=[make_experience("Helping at my uncle's farm", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the turn is planned
        actual = _plan(given_no_clarify_bundle, given_state)

        # THEN expect no clarification
        assert actual.directive.action != "CLARIFY_TYPE"

    def test_is_skipped_when_the_flow_leaves_it_out(self, given_bundle: FlowBundle):
        # GIVEN a flow with no clarify block at all
        given_no_block_bundle = make_bundle(strategy={
            **given_bundle.flow.config.strategy.model_dump(), "clarify_unknown_type": None})
        given_state = make_state(
            given_no_block_bundle,
            experiences=[make_experience("Helping at my uncle's farm", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the turn is planned
        actual = _plan(given_no_block_bundle, given_state)

        # THEN expect no clarification
        assert actual.directive.action != "CLARIFY_TYPE"

    def test_a_resolved_type_counts_as_answering_the_clarification(self, given_bundle: FlowBundle):
        # GIVEN an experience that was asked about and whose type the answer settled
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Helping at my uncle's farm", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="unknown_type", id="exp_0"))
        given_before = given_state.snapshot()
        given_state.experiences[0].experience_type = SELF

        # WHEN the turn is diffed
        actual = compute_diff(given_before, given_state, flow=given_bundle.flow.config)

        # THEN expect the clarification to count as answered
        assert actual.addressed_current_target is True

    def test_a_clarification_about_an_experience_that_is_gone_is_ignored(self, given_bundle: FlowBundle):
        # GIVEN an interview whose clarification was about an experience since merged away
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="unknown_type", id="exp_99"))

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the turn to carry on rather than fail
        assert actual.directive.action == "ASK_TOPIC"


class TestSettleDepth:
    """Tests for the counters that decide when an experience has been probed enough."""

    def test_an_experience_is_finished_after_the_flows_question_quota(self, given_bundle: FlowBundle):
        # GIVEN an experience that has already taken two of its three depth questions
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, responsibilities=["I served customers"],
                                         reported_under_topic_id=PAID_TOPIC, depth_questions_asked=2)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN the third is answered
        _plan(given_bundle, given_state,
              fake_extraction(AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I swept up"])))

        # THEN expect it to be finished, and to say why
        assert given_state.experiences[0].status == "COMPLETE"
        assert given_state.experiences[0].depth_ended_by == "questions_per_experience"

    def test_an_experience_is_finished_early_once_it_has_enough_tasks(self, given_bundle: FlowBundle):
        # GIVEN a flow that stops probing at two responsibilities
        given_target_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(), "task_target": 2})
        given_state = make_state(
            given_target_bundle,
            experiences=[make_experience("Shop assistant", WAGED, responsibilities=["I served customers"],
                                         reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN a second responsibility arrives
        _plan(given_target_bundle, given_state,
              fake_extraction(AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I swept up"])))

        # THEN expect it to be finished on the task target, well before its question quota
        assert given_state.experiences[0].status == "COMPLETE"
        assert given_state.experiences[0].depth_ended_by == "task_target"
        assert given_state.experiences[0].depth_questions_asked == 1

    def test_an_experience_that_already_has_enough_tasks_is_finished_without_being_probed(
            self, given_bundle: FlowBundle):
        # GIVEN a flow that stops probing at two responsibilities
        given_target_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(), "task_target": 2})
        # AND an experience volunteered with two of them, which was never the depth target
        given_state = make_state(
            given_target_bundle,
            experiences=[make_experience("Selling tomatoes", SELF,
                                         responsibilities=["I sell tomatoes", "I count the money"],
                                         reported_under_topic_id=OWN_ACCOUNT_TOPIC)],
            current_target=CurrentTarget(kind="topic", id=OWN_ACCOUNT_TOPIC))

        # WHEN the turn is planned
        _plan(given_target_bundle, given_state)

        # THEN expect it to be finished already
        assert given_state.experiences[0].status == "COMPLETE"
        assert given_state.experiences[0].depth_ended_by == "task_target"

    def test_an_experience_is_finished_when_it_stops_yielding_anything_new(self, given_bundle: FlowBundle):
        # GIVEN a flow that gives up after two answers that add nothing
        given_give_up_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(),
            "stop_when_no_new_info": True, "max_attempts_without_new_info": 2, "questions_per_experience": 5})
        given_state = make_state(
            given_give_up_bundle,
            experiences=[make_experience("Shop assistant", WAGED, responsibilities=["I served customers"],
                                         reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN two answers in a row add nothing
        _plan(given_give_up_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"))
        assert given_state.experiences[0].status == "COLLECTING"
        given_state.turn_tracking.current_target = CurrentTarget(kind="experience", id="exp_0")
        _plan(given_give_up_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"))

        # THEN expect it to be finished, and to say why
        assert given_state.experiences[0].status == "COMPLETE"
        assert given_state.experiences[0].depth_ended_by == "no_new_info"

    def test_giving_up_waits_for_the_flows_minimum_number_of_questions(self, given_bundle: FlowBundle):
        # GIVEN a flow that gives up on dry answers, but not before three questions
        given_patient_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(),
            "stop_when_no_new_info": True, "max_attempts_without_new_info": 1,
            "min_questions_before_stop": 3, "questions_per_experience": 5})
        given_state = make_state(
            given_patient_bundle,
            experiences=[make_experience("Shop assistant", WAGED, responsibilities=["I served customers"],
                                         reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN the first answer adds nothing
        _plan(given_patient_bundle, given_state, fake_extraction(intent="VAGUE_OR_OFF_TOPIC"))

        # THEN expect it still to be open, because the flow asked for three questions first
        assert given_state.experiences[0].status == "COLLECTING"
        assert given_state.experiences[0].attempts_without_new_info == 1

    def test_a_useful_answer_resets_the_count_of_dry_ones(self, given_bundle: FlowBundle):
        # GIVEN an experience whose last answer added nothing
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        given_state.experiences[0].attempts_without_new_info = 1

        # WHEN the next answer adds something
        _plan(given_bundle, given_state,
              fake_extraction(AddResponsibilitiesCall(experience_id="exp_0", responsibilities=["I swept up"])))

        # THEN expect the dry run to be forgotten
        assert given_state.experiences[0].attempts_without_new_info == 0

    def test_depth_counters_are_left_alone_when_the_flow_has_no_depth_phase(self):
        # GIVEN a flow with no depth phase
        given_no_depth_bundle = make_bundle(depth=None)
        given_state = make_state(
            given_no_depth_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN a turn is planned against an experience target
        _plan(given_no_depth_bundle, given_state)

        # THEN expect nothing to be counted against it
        assert given_state.experiences[0].depth_questions_asked == 0
        assert given_state.experiences[0].status == "COLLECTING"

    def test_a_depth_question_about_an_experience_that_is_gone_is_ignored(self, given_bundle: FlowBundle):
        # GIVEN an interview whose depth question was about an experience since merged away
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="experience", id="exp_99"))

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the turn to carry on rather than fail
        assert actual.directive.action == "ASK_TOPIC"


class TestHardStops:
    """Tests for the two things that end an interview whatever the cascade would have chosen."""

    def test_closes_when_the_question_budget_is_spent(self, given_bundle: FlowBundle):
        # GIVEN an interview that has used its whole budget
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions,
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the next turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect it to close on the budget, with the flow's closing text sent verbatim
        assert actual.directive.action == "CLOSE"
        assert actual.directive.reason == "budget_reached"
        assert actual.directive.base_text == given_bundle.flow.config.closing.text
        assert actual.directive.ask_mode == given_bundle.flow.config.closing.ask_mode
        assert actual.directive.phase == "closing"
        assert actual.finish_reason == "budget_reached"

    def test_closes_when_the_person_asks_to_stop(self, given_bundle: FlowBundle):
        # GIVEN an interview with plenty of budget left
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person asks to stop
        actual = _plan(given_bundle, given_state, fake_extraction(intent="USER_REQUESTED_STOP"))

        # THEN expect it to close, saying so
        assert actual.directive.action == "CLOSE"
        assert actual.directive.reason == "user_requested_stop"
        assert actual.finish_reason == "user_requested_stop"

    def test_closing_does_not_use_a_question(self, given_bundle: FlowBundle):
        # GIVEN an interview partway through its budget
        given_state = make_state(given_bundle, questions_used=4,
                                 current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the person asks to stop
        _plan(given_bundle, given_state, fake_extraction(intent="USER_REQUESTED_STOP"))

        # THEN expect the closing message not to count against the budget
        assert given_state.turn_tracking.questions_used == 4

    def test_the_budget_is_checked_before_the_persons_request_to_stop(self, given_bundle: FlowBundle):
        # GIVEN an interview that has used its whole budget
        given_state = make_state(given_bundle, questions_used=given_bundle.flow.config.strategy.max_questions)

        # WHEN the person also asks to stop on that turn
        actual = _plan(given_bundle, given_state, fake_extraction(intent="USER_REQUESTED_STOP"))

        # THEN expect the budget to be the reason on record
        assert actual.finish_reason == "budget_reached"


class TestRephrase:
    """Tests for the first step of the cascade: asking the same thing again, differently."""

    def test_asks_the_topic_again_in_our_own_words_when_the_person_did_not_follow(self, given_bundle: FlowBundle):
        # GIVEN an interview that asked about unpaid work
        given_state = make_state(given_bundle, active_topic_index=2,
                                 current_target=CurrentTarget(kind="topic", id=UNPAID_TOPIC))

        # WHEN the person asks what we mean
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect the same topic again, phrased by the Interviewer rather than read out verbatim
        assert actual.directive.action == "ASK_TOPIC"
        assert actual.directive.reason == "rephrase"
        assert actual.directive.ask_mode == "adapted"
        assert actual.directive.target == CurrentTarget(kind="topic", id=UNPAID_TOPIC, is_rephrase=True)
        assert actual.directive.base_text == given_bundle.flow.config.topics[2].question

    def test_does_not_rephrase_a_topic_that_has_run_out_of_attempts(self, given_bundle: FlowBundle):
        # GIVEN a topic that has already used all its discovery attempts
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].status = "EXHAUSTED"

        # WHEN the person asks what we mean
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect the interview to move on instead
        assert actual.directive.reason != "rephrase"

    def test_does_not_rephrase_when_the_person_answered_as_well_as_asked(self, given_bundle: FlowBundle):
        # GIVEN an interview that asked about paid work
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the answer both queries the question and reports a job
        actual = _plan(given_bundle, given_state,
                       fake_extraction(added("Shop assistant", WAGED), intent="ASKED_CLARIFICATION"))

        # THEN expect the interview to move on rather than ask again
        assert actual.directive.reason != "rephrase"

    def test_does_not_rephrase_a_question_that_was_not_about_a_topic(self, given_bundle: FlowBundle):
        # GIVEN an interview probing one experience
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN the person asks what we mean
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect depth to carry on rather than a topic to be rephrased
        assert actual.directive.reason != "rephrase"

    def test_does_not_rephrase_when_nothing_was_asked_yet(self, given_bundle: FlowBundle):
        # GIVEN an interview that is not waiting on any question
        given_state = make_state(given_bundle, current_target=None)

        # WHEN the person asks what we mean
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect the interview to carry on
        assert actual.directive.reason != "rephrase"

    def test_does_not_rephrase_a_topic_the_flow_no_longer_has(self, given_bundle: FlowBundle):
        # GIVEN an interview whose last question was about a topic no longer in the flow
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id="a_dropped_topic"))
        given_state.topic_coverage["a_dropped_topic"] = given_state.topic_coverage[PAID_TOPIC].model_copy()

        # WHEN the person asks what we mean
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect the interview to carry on
        assert actual.directive.reason != "rephrase"


class TestReserveDeadline:
    """Tests for forcing the remaining topics out before the budget gets too tight to ask them."""

    def test_forces_a_pending_topic_when_the_budget_is_nearly_gone(self, given_bundle: FlowBundle):
        # GIVEN a flow that keeps two questions in hand after its topics
        # AND an interview deep in one experience with four questions left and two topics unasked
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions - 4,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the next unasked topic rather than another depth question
        assert actual.directive.action == "ASK_TOPIC"
        assert actual.directive.reason == "reserve_deadline"
        assert actual.directive.target.id == OWN_ACCOUNT_TOPIC

    def test_leaves_the_interview_alone_while_there_is_room(self, given_bundle: FlowBundle):
        # GIVEN the same interview with plenty of budget left
        given_state = make_state(
            given_bundle,
            questions_used=0,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect depth to carry on
        assert actual.directive.reason != "reserve_deadline"

    def test_is_skipped_when_every_topic_has_been_asked(self, given_bundle: FlowBundle):
        # GIVEN an interview with little budget left but no topics outstanding
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions - 1,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        for given_coverage in given_state.topic_coverage.values():
            given_coverage.status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect depth to carry on
        assert actual.directive.reason != "reserve_deadline"

    def test_is_skipped_when_the_flow_does_not_reserve_anything(self, given_bundle: FlowBundle):
        # GIVEN a flow that keeps nothing in hand
        given_no_reserve_bundle = make_bundle(strategy={
            **given_bundle.flow.config.strategy.model_dump(), "reserve_questions_after_topics": None})
        given_state = make_state(
            given_no_reserve_bundle,
            questions_used=given_no_reserve_bundle.flow.config.strategy.max_questions - 1,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_no_reserve_bundle, given_state)

        # THEN expect depth to carry on right up to the budget
        assert actual.directive.reason != "reserve_deadline"


    def test_comes_before_a_type_clarification(self, given_bundle: FlowBundle):
        # GIVEN four questions left, two topics unasked, a reserve of two
        # AND an experience of unknown type waiting to be clarified
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions - 4,
            experiences=[make_experience("Helping out", "UNKNOWN", reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the pending topic, so the clarification cannot take the slot it needs
        assert (actual.directive.action, actual.directive.reason) == ("ASK_TOPIC", "reserve_deadline")

    def test_asks_a_topic_not_yet_asked_before_retrying_one_that_was(self, given_bundle: FlowBundle):
        # GIVEN the paid-work topic was asked once with no answer, and own-account work was never asked
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions - 3,
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1
        given_state.topic_coverage[UNPAID_TOPIC].status = "COVERED"

        # WHEN the person answers with nothing and the deadline is reached
        actual = _plan(given_bundle, given_state)

        # THEN expect the topic never asked, so the retry cannot take its slot
        assert (actual.directive.reason, actual.directive.target.id) == ("reserve_deadline", OWN_ACCOUNT_TOPIC)

    def test_rephrases_the_topic_due_when_the_person_asked_what_it_meant(self, given_bundle: FlowBundle):
        # GIVEN the only pending topic was just asked and the deadline is reached
        given_state = make_state(
            given_bundle,
            questions_used=given_bundle.flow.config.strategy.max_questions - 3,
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].attempts = 1
        for topic_id in (OWN_ACCOUNT_TOPIC, UNPAID_TOPIC):
            given_state.topic_coverage[topic_id].status = "COVERED"

        # WHEN the person asks what the question meant
        actual = _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect that topic, rephrased
        assert actual.directive.reason == "reserve_deadline"
        assert actual.directive.target.id == PAID_TOPIC
        assert actual.directive.target.is_rephrase is True


class TestTopicPolicy:
    """Tests for the three ways a flow can decide whether a topic still needs asking."""

    def test_skip_if_answered_leaves_out_a_topic_the_person_volunteered(self, given_bundle: FlowBundle):
        # GIVEN an interview where own-account work came up while we were on another topic
        given_state = make_state(given_bundle)
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"
        given_state.topic_coverage[OWN_ACCOUNT_TOPIC].status = "PARTIAL"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the interview to skip past it to the next topic
        assert actual.directive.target.id == UNPAID_TOPIC

    def test_always_ask_asks_a_topic_even_when_it_came_up_in_passing(self, given_bundle: FlowBundle):
        # GIVEN an interview where unpaid work came up while we were on another topic
        given_state = make_state(given_bundle)
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"
        given_state.topic_coverage[OWN_ACCOUNT_TOPIC].status = "COVERED"
        given_state.topic_coverage[UNPAID_TOPIC].status = "PARTIAL"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect it to be asked anyway, because the flow always asks it
        assert actual.directive.target.id == UNPAID_TOPIC
        assert actual.directive.ask_mode == "fixed"

    def test_adapt_if_partial_lets_the_interviewer_phrase_a_topic_that_came_up_in_passing(
            self, given_bundle: FlowBundle):
        # GIVEN a flow whose second topic is adapted when it has come up already
        given_adapt_bundle = make_bundle(topics=[
            given_bundle.flow.config.topics[0].model_dump(),
            {**given_bundle.flow.config.topics[1].model_dump(), "policy": "adapt_if_partial"},
            given_bundle.flow.config.topics[2].model_dump()])
        given_state = make_state(given_adapt_bundle)
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"
        given_state.topic_coverage[OWN_ACCOUNT_TOPIC].status = "PARTIAL"

        # WHEN the turn is planned
        actual = _plan(given_adapt_bundle, given_state)

        # THEN expect it to be asked, phrased by the Interviewer rather than read out verbatim
        assert actual.directive.target.id == OWN_ACCOUNT_TOPIC
        assert actual.directive.ask_mode == "adapted"

    def test_adapt_if_partial_reads_the_question_out_when_the_topic_is_new(self, given_bundle: FlowBundle):
        # GIVEN the same flow, with the topic not yet touched
        given_adapt_bundle = make_bundle(topics=[
            given_bundle.flow.config.topics[0].model_dump(),
            {**given_bundle.flow.config.topics[1].model_dump(), "policy": "adapt_if_partial"},
            given_bundle.flow.config.topics[2].model_dump()])
        given_state = make_state(given_adapt_bundle)
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_adapt_bundle, given_state)

        # THEN expect the flow's own ask mode
        assert actual.directive.target.id == OWN_ACCOUNT_TOPIC
        assert actual.directive.ask_mode == "fixed"


class TestDepthOrder:
    """Tests for which experience the interview probes next."""

    def _given_three_experiences(self, bundle: FlowBundle) -> ConversationFlowState:
        """Three open experiences under one topic, with different task counts and types."""
        state = make_state(
            bundle,
            experiences=[
                make_experience("Shop assistant", WAGED, responsibilities=["a"], reported_under_topic_id=PAID_TOPIC),
                make_experience("Selling tomatoes", SELF, responsibilities=["a", "b", "c"],
                                reported_under_topic_id=PAID_TOPIC),
                make_experience("Helping at home", UNPAID, responsibilities=["a", "b"],
                                reported_under_topic_id=PAID_TOPIC),
            ],
            current_target=CurrentTarget(kind="topic_follow_up", id=PAID_TOPIC))
        state.topic_coverage[PAID_TOPIC].status = "COVERED"
        state.topic_coverage[PAID_TOPIC].follow_up_dry = True
        for coverage in state.topic_coverage.values():
            coverage.status = "COVERED"
            coverage.follow_up_dry = True
        return state

    def test_order_found_probes_them_in_the_order_they_were_reported(self, given_bundle: FlowBundle):
        # GIVEN three open experiences and a flow that takes them as they came
        given_state = self._given_three_experiences(given_bundle)

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the first one reported
        assert actual.directive.target_experience_id == "exp_0"
        assert actual.directive.reason == "depth_new"

    def test_most_tasks_first_probes_the_richest_experience_first(self, given_bundle: FlowBundle):
        # GIVEN a flow that probes whichever experience already has the most to say
        given_rich_first_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(), "order": "most_tasks_first"})
        given_state = self._given_three_experiences(given_rich_first_bundle)

        # WHEN the turn is planned
        actual = _plan(given_rich_first_bundle, given_state)

        # THEN expect the one with three responsibilities
        assert actual.directive.target_experience_id == "exp_1"

    def test_priority_types_probes_the_flows_preferred_kind_of_work_first(self, given_bundle: FlowBundle):
        # GIVEN a flow that puts unpaid work first
        given_priority_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(),
            "order": "priority_types", "priority_types": [UNPAID, SELF]})
        given_state = self._given_three_experiences(given_priority_bundle)

        # WHEN the turn is planned
        actual = _plan(given_priority_bundle, given_state)

        # THEN expect the unpaid experience, even though it was reported last
        assert actual.directive.target_experience_id == "exp_2"

    def test_a_type_the_flow_does_not_rank_comes_last(self, given_bundle: FlowBundle):
        # GIVEN a flow that ranks only one kind of work
        given_priority_bundle = make_bundle(depth={
            **given_bundle.flow.config.depth.model_dump(),
            "order": "priority_types", "priority_types": [UNPAID]})
        given_state = self._given_three_experiences(given_priority_bundle)
        # AND the preferred one already finished
        given_state.experiences[2].status = "COMPLETE"

        # WHEN the turn is planned
        actual = _plan(given_priority_bundle, given_state)

        # THEN expect the unranked ones to be ordered by how much they already have to say
        assert actual.directive.target_experience_id == "exp_1"

    def test_the_experience_being_probed_stays_the_target_until_it_is_finished(self, given_bundle: FlowBundle):
        # GIVEN an interview partway through probing the second experience
        given_state = self._given_three_experiences(given_bundle)
        given_state.turn_tracking.current_target = CurrentTarget(kind="experience", id="exp_1")

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect it to stay on that experience rather than jump back to the first
        assert actual.directive.target_experience_id == "exp_1"
        assert actual.directive.reason == "depth_sticky"

    def test_moves_on_once_the_experience_being_probed_is_finished(self, given_bundle: FlowBundle):
        # GIVEN an interview whose current experience has just taken its last depth question
        given_state = self._given_three_experiences(given_bundle)
        given_state.experiences[1].depth_questions_asked = 2
        given_state.turn_tracking.current_target = CurrentTarget(kind="experience", id="exp_1")

        # WHEN the last answer comes in
        actual = _plan(given_bundle, given_state,
                       fake_extraction(AddResponsibilitiesCall(experience_id="exp_1", responsibilities=["d"])))

        # THEN expect the interview to move to the next open experience
        assert given_state.experiences[1].status == "COMPLETE"
        assert actual.directive.target_experience_id == "exp_0"
        assert actual.directive.reason == "depth_new"

    def test_a_depth_question_carries_the_flows_guidance_and_no_canned_text(self, given_bundle: FlowBundle):
        # GIVEN three open experiences
        given_state = self._given_three_experiences(given_bundle)

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the Interviewer to be given the flow's depth guidance and left to phrase it
        assert actual.directive.action == "ASK_DEPTH"
        assert actual.directive.ask_mode == "adapted"
        assert actual.directive.phase == "depth"
        assert actual.directive.base_text is None
        assert actual.directive.guidance_override == given_bundle.flow.config.depth.guidance


class TestMilestones:
    """Tests for which experiences the planner hands to the orchestrator for skill linking."""

    def test_hands_over_an_experience_as_soon_as_it_is_finished(self, given_bundle: FlowBundle):
        # GIVEN a flow that links skills as each experience is finished
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC,
                                         depth_questions_asked=2)],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN its last depth question is answered
        actual = _plan(given_bundle, given_state)

        # THEN expect it to be handed over
        assert actual.experiences_to_link == ["exp_0"]

    def test_does_not_hand_over_an_experience_twice(self, given_bundle: FlowBundle):
        # GIVEN a finished experience whose skills have already been linked
        given_state = make_state(
            given_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC,
                                         status="COMPLETE", skills_linked=True)],
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN the next turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect nothing to be handed over again
        assert not actual.experiences_to_link

    def test_hands_over_everything_still_unlinked_when_the_interview_closes(self):
        # GIVEN a flow that links at the end, with one finished and one unfinished experience
        given_end_bundle = make_bundle(milestones={
            "link_skills": {"trigger": "on_interview_end", "surface_to_user": True}})
        given_state = make_state(
            given_end_bundle,
            questions_used=given_end_bundle.flow.config.strategy.max_questions,
            experiences=[make_experience("Shop assistant", WAGED, status="COMPLETE"),
                         make_experience("Selling tomatoes", SELF)])

        # WHEN the interview closes
        actual = _plan(given_end_bundle, given_state)

        # THEN expect both to be handed over, finished or not
        assert actual.directive.action == "CLOSE"
        assert actual.experiences_to_link == ["exp_0", "exp_1"]

    def test_hands_over_nothing_before_the_end_when_the_flow_links_at_the_end(self):
        # GIVEN a flow that links at the end, with a finished experience
        given_end_bundle = make_bundle(milestones={
            "link_skills": {"trigger": "on_interview_end", "surface_to_user": True}})
        given_state = make_state(
            given_end_bundle,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC,
                                         status="COMPLETE")],
            current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN a turn partway through is planned
        actual = _plan(given_end_bundle, given_state)

        # THEN expect nothing to be handed over yet
        assert actual.directive.action != "CLOSE"
        assert not actual.experiences_to_link

    def test_hands_over_nothing_at_all_when_the_flow_never_links(self):
        # GIVEN a flow that never links skills
        given_never_bundle = make_bundle(milestones={
            "link_skills": {"trigger": "never", "surface_to_user": False}})
        given_state = make_state(
            given_never_bundle,
            questions_used=given_never_bundle.flow.config.strategy.max_questions,
            experiences=[make_experience("Shop assistant", WAGED, status="COMPLETE")])

        # WHEN the interview closes
        actual = _plan(given_never_bundle, given_state)

        # THEN expect nothing to be handed over
        assert actual.directive.action == "CLOSE"
        assert not actual.experiences_to_link


class TestTurnTracking:
    """Tests for the counters the planner leaves behind for the next turn."""

    def test_each_question_costs_one_from_the_budget(self, given_bundle: FlowBundle):
        # GIVEN an interview that has asked three questions
        given_state = make_state(given_bundle, questions_used=3,
                                 current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))

        # WHEN another question is planned
        _plan(given_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the budget to have gone down by one
        assert given_state.turn_tracking.questions_used == 4

    def test_the_new_question_becomes_what_the_next_turn_is_about(self, given_bundle: FlowBundle):
        # GIVEN an interview on the first topic
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the next topic is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the state to follow the directive, including which topic is active
        assert given_state.turn_tracking.current_target == actual.directive.target
        assert given_state.turn_tracking.phase == actual.directive.phase
        assert given_state.turn_tracking.active_topic_index == 1

    def test_asking_the_same_thing_again_counts_as_another_attempt(self, given_bundle: FlowBundle):
        # GIVEN an interview that asked about unpaid work
        given_state = make_state(given_bundle, active_topic_index=2,
                                 current_target=CurrentTarget(kind="topic", id=UNPAID_TOPIC))

        # WHEN the person asks what we mean and the question is put again
        _plan(given_bundle, given_state, fake_extraction(intent="ASKED_CLARIFICATION"))

        # THEN expect the repeat to be counted
        assert given_state.turn_tracking.attempts_on_current_target == 1

    def test_moving_on_resets_the_attempt_count(self, given_bundle: FlowBundle):
        # GIVEN an interview that has asked the same thing twice
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.turn_tracking.attempts_on_current_target = 2
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN it moves on to the next topic
        _plan(given_bundle, given_state)

        # THEN expect the count to start again
        assert given_state.turn_tracking.attempts_on_current_target == 0


class TestTraceTags:
    """Tests that every directive can be traced back to a known reason."""

    def test_every_reason_the_planner_emits_is_a_declared_tag(self, given_bundle: FlowBundle):
        # GIVEN a full interview and a handful of edge cases
        actual_conversation = ScriptedConversation(given_bundle)
        actual_conversation.answer("I worked in a shop",
                                   fake_extraction(added("Shop assistant", WAGED, "I served customers")))
        actual_conversation.answer("what do you mean?", fake_extraction(intent="ASKED_CLARIFICATION"))
        actual_conversation.answer("I helped at a farm", fake_extraction(added("Helping at a farm", "UNKNOWN")))
        actual_conversation.answer("that is enough", fake_extraction(intent="USER_REQUESTED_STOP"))

        # WHEN the trace is read
        actual_reasons = {reason for _, reason, _ in actual_conversation.trace}

        # THEN expect every tag to be one the planner declares
        assert actual_reasons <= set(PLANNER_REASONS)
        # AND expect the edge cases to have shown up
        assert {"opener", "clarify_unknown", "user_requested_stop"} <= actual_reasons


class TestEndOfTopicsSweep:
    """Tests for finishing off whatever is left once every topic has been asked."""

    def test_probes_an_experience_left_over_from_an_earlier_topic(self, given_bundle: FlowBundle):
        # GIVEN every topic covered, but an experience from the first topic still unfinished
        given_state = make_state(
            given_bundle, active_topic_index=2,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC)],
            current_target=CurrentTarget(kind="topic", id=UNPAID_TOPIC))
        for given_coverage in given_state.topic_coverage.values():
            given_coverage.status = "COVERED"
            given_coverage.follow_up_dry = True

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the leftover experience to be picked up rather than the interview closing
        assert actual.directive.action == "ASK_DEPTH"
        assert actual.directive.target_experience_id == "exp_0"

    def test_closes_once_nothing_is_left_to_ask(self, given_bundle: FlowBundle):
        # GIVEN every topic covered and every experience finished
        given_state = make_state(
            given_bundle, active_topic_index=2,
            experiences=[make_experience("Shop assistant", WAGED, reported_under_topic_id=PAID_TOPIC,
                                         status="COMPLETE")],
            current_target=CurrentTarget(kind="topic", id=UNPAID_TOPIC))
        for given_coverage in given_state.topic_coverage.values():
            given_coverage.status = "COVERED"
            given_coverage.follow_up_dry = True

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state)

        # THEN expect the interview to close, having met its goals
        assert actual.directive.action == "CLOSE"
        assert actual.directive.reason == "all_goals_met"
        assert actual.finish_reason == "all_goals_met"

    def test_a_follow_up_is_not_offered_for_a_topic_nobody_reported_anything_for(self, given_bundle: FlowBundle):
        # GIVEN a topic that was ruled out rather than answered
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic", id=PAID_TOPIC))
        given_state.topic_coverage[PAID_TOPIC].status = "COVERED"

        # WHEN the turn is planned
        actual = _plan(given_bundle, given_state, fake_extraction(
            MarkTopicCoveredCall(topic=PAID_TOPIC, reason="none_reported")))

        # THEN expect the interview to move on to the next topic, with nothing to follow up on
        assert actual.directive.action == "ASK_TOPIC"
        assert actual.directive.target.id == OWN_ACCOUNT_TOPIC

    def test_a_flow_with_no_topics_at_all_closes_straight_away(self):
        # GIVEN a flow with no topics and a broad opener
        given_topicless_bundle = make_bundle(
            topics=(),
            opener={"ask_mode": "adapted", "intro": None, "ask_first_topic": False,
                    "question": "What work have you done?"})
        given_state = make_state(given_topicless_bundle, current_target=None)

        # WHEN the person reports nothing
        actual = _plan(given_topicless_bundle, given_state, fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the interview to close
        assert actual.directive.action == "CLOSE"
        assert actual.directive.reason == "all_goals_met"
