# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for every metric a harness conversation is scored on.

These run in normal CI, with no model and no network. A metric that is wrong would make a nightly
report lie in whichever direction it is wrong, and nobody would be able to tell from the report
itself, so each one is pinned here against a conversation built by hand.
"""
import pytest

from app.agent.experience.work_type import WorkType
from evaluation_tests.conversation_flows import metrics
from evaluation_tests.conversation_flows._test_builders import (
    OWN_ACCOUNT_TOPIC,
    PAID_TOPIC,
    SELF,
    UNPAID_TOPIC,
    UNPAID_TYPE,
    WAGED,
    a_state,
    a_trace,
    an_entity,
    an_experience,
)
from evaluation_tests.conversation_flows.personas import GroundTruth, GroundTruthExperience, Persona


def a_persona(*, expect_stop: bool = False,
              experiences: list[GroundTruthExperience] | None = None) -> Persona:
    """A persona with only the ground truth the test under way is about."""
    return Persona(id="a_persona",
                   simulated_user_prompt="You are someone with a work history.",
                   ground_truth=GroundTruth(expect_stop=expect_stop, experiences=list(experiences or [])))


def ground_truth(title: str, *responsibilities: str,
                 experience_type: str = WAGED) -> GroundTruthExperience:
    """One piece of work the persona says they did."""
    return GroundTruthExperience(title=title, experience_type=experience_type,
                                 key_responsibilities=list(responsibilities))


class TestSpecAdherenceMetrics:
    """Tests for the metrics that say whether the harness followed the flow it was given."""

    def test_topics_resolved_rate_counts_both_answered_and_exhausted_topics(self):
        # GIVEN an interview in which one topic was answered, one ran out of attempts and one was never settled
        given_state = a_state(topic_statuses={PAID_TOPIC: "COVERED",
                                              OWN_ACCOUNT_TOPIC: "EXHAUSTED",
                                              UNPAID_TOPIC: "NOT_COVERED"})

        # WHEN the share of resolved topics is measured
        # THEN expect two of the three to count as resolved
        assert metrics.topics_resolved_rate(given_state) == pytest.approx(2 / 3)

    def test_a_topic_that_was_only_touched_in_passing_does_not_count_as_resolved(self):
        # GIVEN an interview in which every topic was only mentioned in passing
        given_state = a_state(topic_statuses={PAID_TOPIC: "PARTIAL",
                                              OWN_ACCOUNT_TOPIC: "PARTIAL",
                                              UNPAID_TOPIC: "PARTIAL"})

        # WHEN the share of resolved topics is measured
        # THEN expect none of them to count
        assert metrics.topics_resolved_rate(given_state) == 0.0

    def test_within_budget_holds_when_the_last_question_is_the_last_one_allowed(self):
        # GIVEN an interview that used every question of its budget and no more
        given_state = a_state(questions_used=30, max_questions=30)

        # WHEN the budget is checked
        # THEN expect it to have been respected
        assert metrics.within_budget(given_state) is True

    def test_within_budget_fails_as_soon_as_one_question_too_many_is_asked(self):
        # GIVEN an interview that asked one question past its budget
        given_state = a_state(questions_used=31, max_questions=30)

        # WHEN the budget is checked
        # THEN expect it to have been broken
        assert metrics.within_budget(given_state) is False

    def test_closed_correctly_holds_when_the_interview_met_its_goals(self):
        # GIVEN a persona who should be interviewed to the end, and an interview that ended that way
        given_persona = a_persona(expect_stop=False)
        given_state = a_state(finished=True, finish_reason="all_goals_met")

        # WHEN the close is checked
        # THEN expect it to be the right one
        assert metrics.closed_correctly(given_state, given_persona) is True

    def test_closing_because_the_budget_ran_out_is_not_closing_correctly(self):
        # GIVEN a persona who should be interviewed to the end, and an interview that ran out of questions
        given_persona = a_persona(expect_stop=False)
        given_state = a_state(finished=True, finish_reason="budget_reached")

        # WHEN the close is checked
        # THEN expect it to count as a failure, even though the person did get a closing message
        assert metrics.closed_correctly(given_state, given_persona) is False

    def test_a_persona_who_asks_to_stop_must_be_closed_for_that_reason(self):
        # GIVEN a persona who asks to stop part-way
        given_persona = a_persona(expect_stop=True)

        # WHEN the interview closes because they asked to
        # THEN expect that to be the right close
        assert metrics.closed_correctly(a_state(finish_reason="user_requested_stop"), given_persona) is True

        # AND WHEN it instead runs to the end of the flow
        # THEN expect that to be wrong, because their request was ignored
        assert metrics.closed_correctly(a_state(finish_reason="all_goals_met"), given_persona) is False

    def test_an_interview_that_never_finished_never_closed_correctly(self):
        # GIVEN an interview that ran out of turns without finishing
        given_state = a_state(finished=False, finish_reason=None)

        # WHEN the close is checked
        # THEN expect it to count as a failure
        assert metrics.closed_correctly(given_state, a_persona()) is False

    def test_unknown_clarified_once_holds_when_each_experience_was_asked_at_most_one_clarifying_question(self):
        # GIVEN an interview that asked about the type of two different experiences, once each
        given_traces = [a_trace(action="CLARIFY_TYPE", target_experience_id="exp_0"),
                        a_trace(action="CLARIFY_TYPE", target_experience_id="exp_1"),
                        a_trace(action="ASK_DEPTH", target_experience_id="exp_0")]

        # WHEN the clarifying questions are counted
        # THEN expect the spec's one-shot rule to have held
        assert metrics.unknown_clarified_once(given_traces) is True

    def test_asking_the_same_experience_to_clarify_twice_breaks_the_one_shot_rule(self):
        # GIVEN an interview that asked about the type of the same experience twice
        given_traces = [a_trace(action="CLARIFY_TYPE", target_experience_id="exp_0"),
                        a_trace(action="CLARIFY_TYPE", target_experience_id="exp_0")]

        # WHEN the clarifying questions are counted
        # THEN expect the rule to have been broken
        assert metrics.unknown_clarified_once(given_traces) is False


class TestMatchingWhatTheFlowHeardAgainstWhatWasSaid:
    """Tests for pairing the harness's ledger with the persona's ground truth."""

    def test_work_told_in_different_words_is_still_the_same_work(self):
        # GIVEN a persona who washes cars, and a harness that titled it differently
        given_truth = [ground_truth("Washing cars at a garage")]
        given_extracted = [an_experience("Car washing at a garage in Industrial Area")]

        # WHEN the two are paired
        actual_matching = metrics.match_experiences(given_extracted, given_truth)

        # THEN expect them to be paired, with nothing missed and nothing invented
        assert actual_matching.matched == {0: 0}
        assert actual_matching.recall == 1.0
        assert actual_matching.precision == 1.0

    def test_work_the_flow_never_heard_about_is_counted_as_missed(self):
        # GIVEN a persona with two pieces of work, of which the harness recorded one
        given_truth = [ground_truth("Washing cars at a garage"), ground_truth("Selling tomatoes at the market")]
        given_extracted = [an_experience("Washing cars at a garage")]

        # WHEN the two are paired
        actual_matching = metrics.match_experiences(given_extracted, given_truth)

        # THEN expect the second to be missed, and recall to say so
        assert actual_matching.missed == [1]
        assert actual_matching.recall == 0.5

        # AND expect precision to be untouched: what it did record was real
        assert actual_matching.precision == 1.0

    def test_work_the_flow_invented_is_counted_against_its_precision(self):
        # GIVEN a persona with one piece of work, and a harness that recorded two
        given_truth = [ground_truth("Washing cars at a garage")]
        given_extracted = [an_experience("Washing cars at a garage"), an_experience("Teaching at a school")]

        # WHEN the two are paired
        actual_matching = metrics.match_experiences(given_extracted, given_truth)

        # THEN expect the invented one to count against precision, and recall to stay perfect
        assert actual_matching.spurious == [1]
        assert actual_matching.precision == 0.5
        assert actual_matching.recall == 1.0

    def test_one_recorded_experience_cannot_be_credited_to_two_of_the_persona_s(self):
        # GIVEN a persona with two similar pieces of work, of which the harness recorded only one
        given_truth = [ground_truth("Selling tomatoes at the market"),
                       ground_truth("Selling tomatoes at the roadside")]
        given_extracted = [an_experience("Selling tomatoes at the market")]

        # WHEN the two are paired
        actual_matching = metrics.match_experiences(given_extracted, given_truth)

        # THEN expect exactly one pair, so the one record is not credited twice
        assert len(actual_matching.matched) == 1
        assert actual_matching.recall == 0.5

    def test_a_persona_with_no_work_history_scores_perfectly_when_nothing_was_recorded(self):
        # GIVEN a persona who has done no work at all, and a harness that recorded nothing
        actual_matching = metrics.match_experiences([], [])

        # THEN expect both recall and precision to hold, as there was nothing to get wrong
        assert actual_matching.recall == 1.0
        assert actual_matching.precision == 1.0

    def test_a_judge_can_pair_work_whose_titles_share_no_words(self):
        # GIVEN a persona whose work the harness titled in words that share nothing with theirs
        given_truth = [ground_truth("Selling second-hand clothes at a stall")]
        given_extracted = [an_experience("Mitumba hustle")]
        given_matching = metrics.match_experiences(given_extracted, given_truth)
        assert not given_matching.matched  # the wording alone cannot pair them

        # WHEN a judge says the two are the same piece of work
        actual_matching = metrics.apply_judged_titles(given_matching, {(0, 0): True})

        # THEN expect them to be paired, and neither missed nor counted as invented
        assert actual_matching.matched == {0: 0}
        assert not actual_matching.missed
        assert not actual_matching.spurious
        assert actual_matching.recall == 1.0

    def test_a_judge_that_says_no_leaves_the_pairing_alone(self):
        # GIVEN a persona whose work the harness did not record, and an unrelated record
        given_truth = [ground_truth("Selling second-hand clothes at a stall")]
        given_extracted = [an_experience("Driving a lorry")]
        given_matching = metrics.match_experiences(given_extracted, given_truth)

        # WHEN a judge says the two are not the same piece of work
        actual_matching = metrics.apply_judged_titles(given_matching, {(0, 0): False})

        # THEN expect one miss and one invented experience, as before
        assert actual_matching.missed == [0]
        assert actual_matching.spurious == [0]


class TestExtractionQualityMetrics:
    """Tests for how well the harness captured what was said."""

    def test_type_accuracy_is_scored_on_the_flow_s_own_experience_types(self):
        # GIVEN two pieces of work, of which the harness classified one correctly
        given_truth = [ground_truth("Washing cars at a garage", experience_type=WAGED),
                       ground_truth("Selling tomatoes at the market", experience_type=SELF)]
        given_extracted = [an_experience("Washing cars at a garage", experience_type=WAGED),
                           an_experience("Selling tomatoes at the market", experience_type=UNPAID_TYPE)]
        given_matching = metrics.match_experiences(given_extracted, given_truth)

        # WHEN the types are scored
        # THEN expect one of the two to be right
        assert metrics.type_accuracy(given_matching, given_extracted, given_truth) == 0.5

    def test_only_work_that_was_found_at_all_is_scored_on_its_type(self):
        # GIVEN a persona whose work the harness never found
        given_truth = [ground_truth("Washing cars at a garage", experience_type=WAGED)]
        given_matching = metrics.match_experiences([], given_truth)

        # WHEN the types are scored
        # THEN expect a perfect score, because the miss belongs to recall, not to type accuracy
        assert metrics.type_accuracy(given_matching, [], given_truth) == 1.0

    def test_responsibility_recall_is_the_share_of_what_they_do_that_was_captured(self):
        # GIVEN four things the persona does, of which a judge found three in the ledger
        # WHEN responsibility recall is measured
        # THEN expect three quarters
        assert metrics.responsibility_recall([True, True, True, False]) == 0.75

    def test_a_persona_who_declares_nothing_they_do_scores_perfect_responsibility_recall(self):
        # GIVEN a persona with no key responsibilities to look for
        # THEN expect nothing to be held against the harness
        assert metrics.responsibility_recall([]) == 1.0

    def test_hallucinated_tasks_rate_is_the_share_of_the_ledger_nothing_supports(self):
        # GIVEN four recorded tasks, of which a judge found one unsupported by anything said
        # WHEN the hallucination rate is measured
        # THEN expect a quarter
        assert metrics.hallucinated_tasks_rate([True, True, True, False]) == 0.25

    def test_an_empty_ledger_cannot_have_hallucinated_anything(self):
        # GIVEN a conversation in which nothing was recorded
        # THEN expect no hallucinations
        assert metrics.hallucinated_tasks_rate([]) == 0.0

    def test_the_same_work_recorded_twice_counts_as_a_duplicate(self):
        # GIVEN a ledger holding one piece of work twice, under slightly different titles
        given_extracted = [an_experience("Washing cars at a garage"),
                           an_experience("Car washing at the garage"),
                           an_experience("Selling tomatoes at the market")]

        # WHEN the duplicates are counted
        # THEN expect one of the three entries to be the duplicate
        assert metrics.duplicate_experience_rate(given_extracted) == pytest.approx(1 / 3)

    def test_different_pieces_of_work_are_not_duplicates(self):
        # GIVEN a ledger holding three different pieces of work
        given_extracted = [an_experience("Washing cars at a garage"),
                           an_experience("Selling tomatoes at the market"),
                           an_experience("Caring for my grandmother")]

        # WHEN the duplicates are counted
        # THEN expect none
        assert metrics.duplicate_experience_rate(given_extracted) == 0.0


class TestQuestionQualityMetrics:
    """Tests for the metrics that say whether the harness asked good questions."""

    def test_guardrail_violation_rate_counts_only_the_questions_the_interviewer_phrased_itself(self):
        # GIVEN two questions the harness phrased, one of which was rejected, and one read from the spec
        given_traces = [a_trace(ask_mode="adapted", violations=["repeated_question"]),
                        a_trace(ask_mode="adapted"),
                        a_trace(ask_mode="fixed", action="ASK_TOPIC", violations=["repeated_question"])]

        # WHEN the violation rate is measured
        # THEN expect one in two, because a question read from the YAML cannot be the model's fault
        assert metrics.guardrail_violation_rate(given_traces) == 0.5

    def test_a_conversation_of_only_fixed_questions_has_no_violations_to_report(self):
        # GIVEN a conversation in which every question came from the spec
        given_traces = [a_trace(ask_mode="fixed", action="ASK_TOPIC"),
                        a_trace(ask_mode="fixed", action="ASK_TOPIC_FOLLOW_UP")]

        # WHEN the violation rate is measured
        # THEN expect nothing to have gone wrong
        assert metrics.guardrail_violation_rate(given_traces) == 0.0

    def test_fallback_rate_counts_the_questions_that_had_to_fall_back_to_a_canned_one(self):
        # GIVEN four questions the harness phrased, one of which fell back
        given_traces = [a_trace(used_fallback=True)] + [a_trace() for _ in range(3)]

        # WHEN the fallback rate is measured
        # THEN expect a quarter
        assert metrics.fallback_rate(given_traces) == 0.25

    def test_style_compliance_is_the_share_of_questions_a_judge_approved(self):
        # GIVEN five questions, of which a judge approved four
        # WHEN style compliance is measured
        # THEN expect four fifths
        assert metrics.style_compliance([True, True, True, True, False]) == 0.8


class TestOutcomeMetrics:
    """Tests for the metrics that say whether the person got what the conversation promised."""

    def test_skills_linked_rate_counts_experiences_that_came_out_with_skills_on_them(self):
        # GIVEN two experiences, of which one was linked and one was not
        given_state = a_state(experiences=[an_experience("Washing cars at a garage"),
                                           an_experience("Selling tomatoes", skills_linked=False,
                                                         top_skills=[])])

        # WHEN the linking rate is measured
        # THEN expect half
        assert metrics.skills_linked_rate(given_state) == 0.5

    def test_an_experience_marked_linked_but_with_no_skills_does_not_count(self):
        # GIVEN an experience the linker claimed but returned nothing for
        given_state = a_state(experiences=[an_experience("Washing cars", skills_linked=True, top_skills=[])])

        # WHEN the linking rate is measured
        # THEN expect it not to count, because an empty skills list is no use to the person
        assert metrics.skills_linked_rate(given_state) == 0.0

    def test_a_person_with_no_work_history_does_not_fail_the_linking_metric(self):
        # GIVEN an interview that collected nothing, which is a valid conversation
        # THEN expect nothing to be held against it
        assert metrics.skills_linked_rate(a_state(experiences=[])) == 1.0

    def test_the_projected_experiences_can_be_rendered_as_a_skills_report(self):
        # GIVEN the experiences as the rest of the backend reads them after the projection
        given_experiences = [an_entity("Washing cars at a garage"),
                             an_entity("Caring for my grandmother", work_type=WorkType.UNSEEN_UNPAID,
                                       uuid="22222222-2222-2222-2222-222222222222")]

        # WHEN the Skills Report is built from them
        # THEN expect it to build
        assert metrics.skills_report_buildable(given_experiences) is True

    def test_an_experience_whose_work_type_the_report_does_not_know_cannot_be_rendered(self):
        # GIVEN an experience carrying a work type that exists only inside the conversation state machine
        given_experiences = [an_entity("Washing cars at a garage", work_type=WorkType.PAID_WORK)]

        # WHEN the Skills Report is built from it
        # THEN expect it not to build, rather than to fail when a jobseeker downloads it
        assert metrics.skills_report_buildable(given_experiences) is False

    def test_a_conversation_that_stayed_inside_the_flow_recommended_nothing(self):
        # GIVEN a conversation answered only by the welcome, the flow and the farewell
        given_agents = ["WELCOME_AGENT", "CONVERSATION_FLOW_AGENT", "CONVERSATION_FLOW_AGENT", "FAREWELL_AGENT"]

        # WHEN the agents that ran are checked
        # THEN expect nothing that could recommend anything to have run
        assert metrics.no_recommendations(given_agents) is True

    def test_reaching_preference_elicitation_means_the_session_left_the_flow(self):
        # GIVEN a conversation that reached preference elicitation
        given_agents = ["WELCOME_AGENT", "CONVERSATION_FLOW_AGENT", "PREFERENCE_ELICITATION_AGENT"]

        # WHEN the agents that ran are checked
        # THEN expect the metric to fail, as the flow must stop at the Skills Report
        assert metrics.no_recommendations(given_agents) is False


class TestRobustnessAndCostMetrics:
    """Tests for what a conversation cost and how often it went wrong."""

    def test_error_turn_rate_is_the_share_of_turns_whose_model_calls_failed(self):
        # GIVEN four turns, one of which failed
        given_traces = [a_trace(is_error_turn=True)] + [a_trace() for _ in range(3)]

        # WHEN the error rate is measured
        # THEN expect a quarter
        assert metrics.error_turn_rate(given_traces) == 0.25

    def test_llm_calls_per_turn_averages_every_call_the_turn_made(self):
        # GIVEN two turns, one with three calls and one with one
        given_traces = [a_trace(llm_calls=3), a_trace(llm_calls=1)]

        # WHEN the calls per turn are averaged
        # THEN expect two
        assert metrics.llm_calls_per_turn(given_traces) == 2.0

    def test_tokens_per_conversation_adds_up_prompts_and_responses(self):
        # GIVEN two turns of one call each, of a hundred prompt and twenty response tokens
        given_traces = [a_trace(llm_calls=1, prompt_tokens=100, response_tokens=20),
                        a_trace(llm_calls=1, prompt_tokens=100, response_tokens=20)]

        # WHEN the tokens are added up
        # THEN expect every token of both turns
        assert metrics.tokens_per_conversation(given_traces) == 240

    def test_p95_turn_latency_is_one_of_the_turns_that_were_actually_measured(self):
        # GIVEN twenty turns, each one second slower than the last
        given_latencies = [float(seconds) for seconds in range(1, 21)]

        # WHEN the 95th percentile is taken
        # THEN expect the nineteenth, so one slow turn in twenty does not set the figure on its own
        assert metrics.p95_turn_latency_s(given_latencies) == 19.0

    def test_the_slowest_turn_is_the_p95_of_a_short_conversation(self):
        # GIVEN a conversation of only three turns
        given_latencies = [1.0, 2.0, 7.0]

        # WHEN the 95th percentile is taken
        # THEN expect the slowest, as there is no tail to cut off
        assert metrics.p95_turn_latency_s(given_latencies) == 7.0

    def test_a_conversation_with_no_turns_costs_nothing_and_fails_nothing(self):
        # GIVEN a conversation that never ran
        # THEN expect every cost and error metric to be the value that means "nothing went wrong"
        assert metrics.error_turn_rate([]) == 0.0
        assert metrics.llm_calls_per_turn([]) == 0.0
        assert metrics.tokens_per_conversation([]) == 0
        assert metrics.p95_turn_latency_s([]) == 0.0
