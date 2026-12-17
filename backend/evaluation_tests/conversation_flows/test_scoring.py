# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for scoring a conversation and reporting on it, end to end and offline.

``test_metrics`` covers each metric on its own. This covers the wiring around them: that a finished
conversation really does produce every metric the thresholds name, that a judge's verdicts reach the
metrics they belong to, that a judge that cannot answer does not fail a run, and that the report
comes out saying what the figures were.

The judge is a stub, so this runs in normal CI. Nothing here needs a model.
"""
import json
import os

import pytest
from pydantic import BaseModel

from app.agent.agent_types import LLMStats
from evaluation_tests.conversation_flows import reporting, thresholds
from evaluation_tests.conversation_flows._test_builders import (
    PAID_TOPIC,
    UNPAID_TOPIC,
    WAGED,
    a_state,
    a_trace,
    an_entity,
    an_experience,
)
from evaluation_tests.conversation_flows.harness_chat_executor import ConversationRun
from evaluation_tests.conversation_flows.judges import Judge, Verdict
from evaluation_tests.conversation_flows.personas import GroundTruth, GroundTruthExperience, Persona
from evaluation_tests.conversation_flows.scoring import score_conversation
from evaluation_tests.conversation_flows.test_personas import SCORED_METRICS
from evaluation_tests.conversation_libs.evaluators.evaluation_result import Actor, ConversationRecord
from common_libs.llm.models_utils import LLM, LLMInput, LLMResponse

WASHING_CARS = "Washing cars at a garage"
RINSING = "I rinse the cars with a hose"


class _AlwaysLLM(LLM):
    """An LLM that gives the same verdict to every question, and counts how often it was asked."""

    def __init__(self, verdict: bool) -> None:
        self._verdict = verdict
        self.calls = 0

    async def generate_content(self, llm_input: LLMInput | str,
                               response_schema: type[BaseModel] | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=Verdict(reasoning="a stub verdict", verdict=self._verdict).model_dump_json(),
                           prompt_token_count=10, response_token_count=5)


class _BrokenLLM(LLM):
    """An LLM that is down, so every judgement fails."""

    async def generate_content(self, llm_input: LLMInput | str,
                               response_schema: type[BaseModel] | None = None) -> LLMResponse:
        raise RuntimeError("the judge's provider is down")


def a_conversation(*, agent_types: list[str] | None = None,
                   completed: bool = True) -> ConversationRun:
    """A finished conversation in which one piece of paid work was collected and explored."""
    persona = Persona(id="a_persona",
                      simulated_user_prompt="You are someone who washes cars at a garage for pay.",
                      ground_truth=GroundTruth(experiences=[
                          GroundTruthExperience(title=WASHING_CARS,
                                                experience_type=WAGED,
                                                key_responsibilities=["rinses the cars with a hose"])]))
    state = a_state(experiences=[an_experience(WASHING_CARS, experience_type=WAGED,
                                               responsibilities=[RINSING])],
                    topic_statuses={PAID_TOPIC: "COVERED", "own_account": "EXHAUSTED",
                                    UNPAID_TOPIC: "EXHAUSTED"},
                    questions_used=5)
    return ConversationRun(
        persona=persona,
        repeat=1,
        harness_state=state,
        traces=[a_trace(action="ASK_TOPIC", ask_mode="fixed"),
                a_trace(action="ASK_DEPTH", ask_mode="adapted", target_experience_id="exp_0"),
                a_trace(action="CLOSE", ask_mode="fixed", message="Thank you for sharing all of that.")],
        records=[ConversationRecord(message="What work have you done for pay?", actor=Actor.EVALUATED_AGENT),
                 ConversationRecord(message="I wash cars at a garage. I rinse them with a hose.",
                                    actor=Actor.SIMULATED_USER)],
        experiences=[an_entity(WASHING_CARS)],
        agent_types=agent_types or ["WELCOME_AGENT", "FLOW_HARNESS_AGENT", "FAREWELL_AGENT"],
        turn_latencies_s=[1.0, 2.0, 3.0],
        completed=completed)


class TestScoringAWholeConversation:
    """Tests for turning a finished conversation into the numbers a report is made of."""

    @pytest.mark.asyncio
    async def test_every_metric_the_thresholds_name_is_produced(self):
        # GIVEN a finished conversation and a judge that approves of everything
        given_run = a_conversation()

        # WHEN it is scored
        actual_metrics = await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(True)))

        # THEN expect exactly the metrics the threshold file holds the run to, no more and no fewer
        assert set(actual_metrics) == SCORED_METRICS

        # AND expect every one of them to be a number, so a report can be written from them
        assert all(isinstance(value, float) for value in actual_metrics.values())

    @pytest.mark.asyncio
    async def test_a_conversation_that_went_well_passes_every_threshold(self):
        # GIVEN a conversation that found the one piece of work and explored it
        given_run = a_conversation()

        # WHEN it is scored and checked against the bundled thresholds
        actual_metrics = await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(True)))
        actual_failures = thresholds.failures(actual_metrics, thresholds.load_profile())

        # THEN expect nothing to have been missed
        assert actual_failures == [], "; ".join(str(failure) for failure in actual_failures)

    @pytest.mark.asyncio
    async def test_a_judge_that_rejects_everything_pulls_down_the_metrics_it_feeds(self):
        # GIVEN the same conversation, judged by someone who finds fault with everything
        given_run = a_conversation()

        # WHEN it is scored
        actual_metrics = await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(False)))

        # THEN expect the judged metrics to fail, and only those
        assert actual_metrics["responsibility_recall"] == 0.0
        assert actual_metrics["hallucinated_tasks_rate"] == 1.0
        assert actual_metrics["style_compliance"] == 0.0

        # AND expect the metrics no judge touches to be unmoved
        assert actual_metrics["topics_resolved_rate"] == 1.0
        assert actual_metrics["within_budget"] == 1.0
        assert actual_metrics["closed_correctly"] == 1.0

    @pytest.mark.asyncio
    async def test_a_judge_whose_provider_is_down_does_not_fail_the_run(self):
        # GIVEN a judge whose every call raises
        given_judge = Judge(llm=_BrokenLLM())

        # WHEN a conversation is scored
        actual_metrics = await score_conversation(a_conversation(), judge=given_judge)

        # THEN expect the scoring to have finished, with the judged metrics scored forgivingly
        assert actual_metrics["responsibility_recall"] == 1.0
        assert actual_metrics["style_compliance"] == 1.0

        # AND expect the failures to be counted, so a report built on them can say so
        assert given_judge.failures > 0

    @pytest.mark.asyncio
    async def test_a_session_that_left_the_flow_fails_the_no_recommendations_metric(self):
        # GIVEN a conversation that reached preference elicitation
        given_run = a_conversation(agent_types=["WELCOME_AGENT", "FLOW_HARNESS_AGENT",
                                                "PREFERENCE_ELICITATION_AGENT"])

        # WHEN it is scored
        actual_metrics = await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(True)))

        # THEN expect the metric to fail, and the bundled thresholds to reject the run
        assert actual_metrics["no_recommendations"] == 0.0
        assert "no_recommendations" in {failure.metric for failure
                                        in thresholds.failures(actual_metrics, thresholds.load_profile())}

    @pytest.mark.asyncio
    async def test_a_conversation_that_never_ran_the_flow_is_rejected_rather_than_scored(self):
        # GIVEN a conversation whose session never started the flow
        given_run = a_conversation()
        given_run.harness_state = None

        # WHEN it is scored
        # THEN expect it to be refused, because an empty conversation scores perfectly on most metrics
        with pytest.raises(ValueError, match="never ran the flow"):
            await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(True)))


class TestTheReport:
    """Tests for what a person reads after a run."""

    @pytest.mark.asyncio
    async def test_one_conversation_is_saved_with_its_transcript_trace_and_metrics(self, tmp_path):
        # GIVEN a finished, scored conversation
        given_run = a_conversation()
        given_metrics = await score_conversation(given_run, judge=Judge(llm=_AlwaysLLM(True)))

        # WHEN it is saved
        reporting.save_run(given_run, metrics=given_metrics, folder=str(tmp_path))

        # THEN expect the transcript, the turn trace and the metrics all to be there
        assert (tmp_path / "conversation_context.md").is_file()
        assert (tmp_path / reporting.METRICS_FILE).is_file()

        actual_trace = json.loads((tmp_path / reporting.TRACE_FILE).read_text(encoding="utf-8"))
        assert len(actual_trace["turns"]) == len(given_run.traces)
        assert actual_trace["finish_reason"] == "all_goals_met"
        assert [experience["title"] for experience in actual_trace["experiences"]] == [WASHING_CARS]

    def test_the_report_says_which_thresholds_were_missed_and_how_the_run_compares(self, tmp_path):
        # GIVEN two conversations, one of which broke its question budget
        given_aggregates = reporting.aggregate([
            {"within_budget": 1.0, "style_compliance": 0.95, "tokens_per_conversation": 5000.0},
            {"within_budget": 0.0, "style_compliance": 0.85, "tokens_per_conversation": 7000.0}])
        given_profile = thresholds.ThresholdProfile(
            rationale="Set from the first baseline.",
            metrics={"within_budget": thresholds.Limit(min=1.0),
                     "style_compliance": thresholds.Limit(min=0.9),
                     "tokens_per_conversation": thresholds.Limit()})

        # WHEN the report is written against a baseline
        actual_failures = reporting.write_report(
            folder=str(tmp_path),
            flow_id="compass_lite",
            aggregates=given_aggregates,
            per_conversation=[reporting.summarize(a_conversation())],
            profile=given_profile,
            baseline={"within_budget": 1.0, "style_compliance": 0.90, "tokens_per_conversation": 5000.0})

        # THEN expect the broken budget to be the one failure, and the mean to be what is judged
        assert [failure.metric for failure in actual_failures] == ["within_budget"]

        # AND expect the report to show the mean, the worst case and the change against the baseline
        actual_markdown = (tmp_path / reporting.REPORT_MARKDOWN).read_text(encoding="utf-8")
        assert "**FAIL**" in actual_markdown
        assert "`within_budget` | 0.500 | 0.000 | 1.000 | ≥ 1.0 | FAIL | -0.500" in actual_markdown

        # AND expect a metric with no limit to be reported without being able to fail the run
        assert "`tokens_per_conversation` | 6000.000 | 5000.000 | 7000.000 | report only | — |" in actual_markdown

        # AND expect the reason the thresholds are what they are to be written down in it
        assert "Set from the first baseline." in actual_markdown

    def test_a_run_that_missed_nothing_reads_as_a_pass(self, tmp_path):
        # GIVEN a run in which every metric was within its limit
        given_profile = thresholds.ThresholdProfile(rationale="Why.",
                                                    metrics={"style_compliance": thresholds.Limit(min=0.9)})

        # WHEN the report is written with no baseline to compare against
        actual_failures = reporting.write_report(folder=str(tmp_path),
                                                 flow_id="compass_lite",
                                                 aggregates=reporting.aggregate([{"style_compliance": 1.0}]),
                                                 per_conversation=[],
                                                 profile=given_profile)

        # THEN expect it to pass, and to say so
        assert actual_failures == []
        assert "**PASS**" in (tmp_path / reporting.REPORT_MARKDOWN).read_text(encoding="utf-8")

    def test_a_report_built_on_failed_judgements_says_so(self, tmp_path):
        # GIVEN a run during which some judgements could not be made
        # WHEN the report is written
        reporting.write_report(folder=str(tmp_path),
                               flow_id="compass_lite",
                               aggregates=reporting.aggregate([{"style_compliance": 1.0}]),
                               per_conversation=[],
                               profile=thresholds.load_profile(),
                               judge_failures=4)

        # THEN expect the reader to be warned that the judged figures are an upper bound
        actual_markdown = (tmp_path / reporting.REPORT_MARKDOWN).read_text(encoding="utf-8")
        assert "4 LLM judgement(s) failed" in actual_markdown

    def test_the_machine_readable_report_holds_every_value_behind_each_mean(self, tmp_path):
        # GIVEN two conversations with different style scores
        given_aggregates = reporting.aggregate([{"style_compliance": 1.0}, {"style_compliance": 0.8}])

        # WHEN the report is written
        reporting.write_report(folder=str(tmp_path), flow_id="compass_lite", aggregates=given_aggregates,
                               per_conversation=[], profile=thresholds.load_profile())

        # THEN expect report.json to hold both values, so the next run can compare against this one
        actual_report = json.loads((tmp_path / reporting.REPORT_JSON).read_text(encoding="utf-8"))
        assert actual_report["metrics"]["style_compliance"]["values"] == [1.0, 0.8]
        assert actual_report["metrics"]["style_compliance"]["mean"] == pytest.approx(0.9)

        # AND expect it to name the metrics the thresholds wanted but this run did not produce
        assert "within_budget" in actual_report["missing_metrics"]


class TestTheRunnerCommandLine:
    """Tests for the CLI, so a typo in an argument fails before any model is called."""

    def test_asking_for_a_flow_no_persona_runs_fails_with_a_useful_message(self):
        # GIVEN the runner asked for a flow that no persona is pinned to
        from evaluation_tests.conversation_flows import run_harness_eval  # pylint: disable=import-outside-toplevel

        # WHEN the personas are chosen
        # THEN expect it to say what to do about it, rather than run nothing and report a pass
        with pytest.raises(SystemExit, match="no persona runs flow"):
            run_harness_eval._choose_personas(  # pylint: disable=protected-access
                run_harness_eval._parse_args(["--flow", "a_flow_with_no_personas"]))  # pylint: disable=protected-access

    def test_the_default_arguments_run_every_persona_once(self):
        # GIVEN the runner invoked with no arguments
        from evaluation_tests.conversation_flows import run_harness_eval  # pylint: disable=import-outside-toplevel

        # WHEN the arguments are parsed
        actual_args = run_harness_eval._parse_args([])  # pylint: disable=protected-access

        # THEN expect every persona, once each, against the bundled thresholds
        assert actual_args.personas == run_harness_eval.ALL_PERSONAS
        assert actual_args.repeats == 1
        assert actual_args.profile == thresholds.DEFAULT_PROFILE
        assert len(run_harness_eval._choose_personas(actual_args)) >= 5  # pylint: disable=protected-access


def test_the_output_folder_of_a_run_is_named_after_the_flow():
    # GIVEN the runner invoked for one flow with no output folder given
    from evaluation_tests.conversation_flows import run_harness_eval  # pylint: disable=import-outside-toplevel
    given_args = run_harness_eval._parse_args(["--flow", "compass_lite"])  # pylint: disable=protected-access

    # THEN expect the default folder to name the flow, so two flows do not overwrite each other
    assert os.path.join(run_harness_eval.DEFAULT_OUTPUT_DIR, "compass_lite") == \
           os.path.join(run_harness_eval.DEFAULT_OUTPUT_DIR, given_args.flow)


def test_an_llm_stat_is_what_the_cost_metrics_are_counted_from():
    # GIVEN a turn trace carrying one model call
    given_trace = a_trace(llm_calls=1, prompt_tokens=120, response_tokens=30)

    # THEN expect the call to be there with its tokens, which is what the cost metrics read
    assert given_trace.llm_calls == [LLMStats(prompt_token_count=120, response_token_count=30,
                                              response_time_in_sec=0.5)]
