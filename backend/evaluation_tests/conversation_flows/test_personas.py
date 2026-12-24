# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the persona files and the thresholds they are scored against.

Both are data a non-engineer is meant to edit, and neither is read until a nightly run. Without these
tests a typo in a persona file or a renamed metric would be found hours later, in the middle of an
expensive run, instead of in the pull request that made it.
"""
from pathlib import Path

import pytest
import yaml

from app.conversation_flows.config.loader import load_flow_bundle
from evaluation_tests.conversation_flows import thresholds
from evaluation_tests.conversation_flows.metrics import AGENTS_A_FLOW_MAY_USE
from evaluation_tests.conversation_flows.personas import PERSONAS_DIR, Persona, load_persona, load_personas

ALL_PERSONAS = load_personas()

SCORED_METRICS = {
    # Spec adherence
    "topics_resolved_rate",
    "within_budget",
    "closed_correctly",
    "unknown_clarified_once",
    "conversation_completed",
    # Extraction
    "experience_recall",
    "experience_precision",
    "type_accuracy",
    "responsibility_recall",
    "hallucinated_tasks_rate",
    "duplicate_experience_rate",
    # Question quality
    "guardrail_violation_rate",
    "fallback_rate",
    "style_compliance",
    # Outcome
    "skills_linked_rate",
    "skills_report_buildable",
    "no_recommendations",
    # Robustness and cost
    "error_turn_rate",
    "llm_calls_per_turn",
    "tokens_per_conversation",
    "p95_turn_latency_s",
}
"""
Every metric ``score_conversation`` produces, written out rather than derived from it.

This is the third, independent statement of the list: the scoring produces one, ``thresholds.yaml``
limits another, and this one ties them together, so that renaming a metric in one place fails a cheap
test instead of a nightly run. Grouped as ``scoring.py`` groups them, one per line, so that adding a
metric is a one-line diff.
"""


class TestThePersonaFiles:
    """Tests for the simulated jobseekers the conversation evaluations interview."""

    def test_there_are_personas_to_run(self):
        # GIVEN the bundled personas folder
        # THEN expect it not to be empty, which would make a whole evaluation run vacuously pass
        assert len(ALL_PERSONAS) >= 5

    @pytest.mark.parametrize("given_path", sorted(PERSONAS_DIR.glob("*.yaml")), ids=lambda path: path.stem)
    def test_every_persona_file_is_valid(self, given_path: Path):
        # GIVEN one persona file
        # WHEN it is read
        actual_persona = load_persona(given_path)

        # THEN expect it to declare the flow and the specs it is interviewed by, and for them to exist
        load_flow_bundle(actual_persona.flow_id, actual_persona.region_context_id)

        # AND expect it to tell the simulated jobseeker enough to hold a conversation
        assert len(actual_persona.simulated_user_prompt.strip()) > 100

        # AND expect a turn limit a conversation could plausibly finish inside
        assert actual_persona.max_turns >= 10

    @pytest.mark.parametrize("given_persona", ALL_PERSONAS, ids=lambda persona: persona.id)
    def test_every_persona_s_ground_truth_uses_types_its_flow_knows(self, given_persona: Persona):
        # GIVEN one persona and the experience types of the flow it is interviewed by
        given_types = {experience_type.id for experience_type in
                       load_flow_bundle(given_persona.flow_id,
                                        given_persona.region_context_id).experience_types.config.types}

        # WHEN the types its ground truth expects are checked
        actual_types = {experience.experience_type for experience in given_persona.ground_truth.experiences}

        # THEN expect every one of them to be a type the flow can actually produce
        assert actual_types <= given_types

    @pytest.mark.parametrize("given_persona", ALL_PERSONAS, ids=lambda persona: persona.id)
    def test_every_persona_s_ground_truth_describes_each_piece_of_work(self, given_persona: Persona):
        # GIVEN one persona
        # THEN expect each piece of work it declares to have a title and something the person does,
        # because without them recall and responsibility recall have nothing to measure
        for experience in given_persona.ground_truth.experiences:
            assert experience.title.strip()
            assert experience.key_responsibilities

    def test_the_personas_cover_the_behaviours_the_flow_has_to_handle(self):
        # GIVEN every bundled persona
        actual_ids = {persona.id for persona in ALL_PERSONAS}

        # THEN expect the conversations the lite flow was designed for to be among them
        assert "lite_no_work_history" in actual_ids          # nothing to report at all
        assert "lite_unpaid_only_caregiver" in actual_ids    # the case the flow exists for
        assert "lite_family_shop_ambiguous" in actual_ids    # an UNKNOWN type to clarify
        assert "lite_requests_stop" in actual_ids            # a person who asks to stop

        # AND expect at least one persona who asks to stop, so that path is exercised
        assert any(persona.ground_truth.expect_stop for persona in ALL_PERSONAS)

    def test_a_persona_whose_id_does_not_match_its_file_name_is_rejected(self, tmp_path: Path):
        # GIVEN a persona file whose declared id is not its file name
        given_path = tmp_path / "some_name.yaml"
        given_path.write_text(yaml.safe_dump({"id": "another_name",
                                              "simulated_user_prompt": "You are someone."}),
                              encoding="utf-8")

        # WHEN it is read
        # THEN expect it to be rejected, because the id names the report files
        with pytest.raises(ValueError, match="which must equal its file name"):
            load_persona(given_path)

    def test_asking_for_a_persona_that_does_not_exist_fails_rather_than_running_fewer(self, tmp_path: Path):
        # GIVEN a folder with one persona in it
        (tmp_path / "only_one.yaml").write_text(
            yaml.safe_dump({"id": "only_one", "simulated_user_prompt": "You are someone."}), encoding="utf-8")

        # WHEN two are asked for by name
        # THEN expect the missing one to be reported, rather than a run that quietly does less
        with pytest.raises(ValueError, match="unknown persona"):
            load_personas(personas_dir=tmp_path, only=["only_one", "not_here"])


class TestTheThresholds:
    """Tests for the limits a conversation evaluation run is held to."""

    def test_the_bundled_profile_sets_a_limit_on_every_metric_that_is_scored(self):
        # GIVEN the bundled threshold profile
        given_profile = thresholds.load_profile()

        # THEN expect it to name exactly the metrics the scoring produces, so neither has drifted
        assert set(given_profile.metrics) == SCORED_METRICS

        # AND expect it to say why its limits are what they are
        assert given_profile.rationale.strip()

    def test_the_deterministic_properties_of_the_orchestrator_must_hold_every_time(self):
        # GIVEN the bundled threshold profile
        given_profile = thresholds.load_profile()

        # THEN expect no slack at all on the things that are decided by code rather than by a model
        for metric in ("within_budget", "topics_resolved_rate", "skills_report_buildable", "no_recommendations"):
            assert given_profile.metrics[metric].min == 1.0

    def test_a_metric_below_its_minimum_fails_the_run(self):
        # GIVEN a profile that asks for a style compliance of at least nine in ten
        given_profile = thresholds.ThresholdProfile(
            metrics={"style_compliance": thresholds.Limit(min=0.9)})

        # WHEN a run comes in at eight in ten
        actual_failures = thresholds.failures({"style_compliance": 0.8}, given_profile)

        # THEN expect it to fail, and to say by how much
        assert [failure.metric for failure in actual_failures] == ["style_compliance"]
        assert "style_compliance = 0.800, min 0.9" == str(actual_failures[0])

    def test_a_metric_above_its_maximum_fails_the_run(self):
        # GIVEN a profile that allows at most one turn in twenty to fail
        given_profile = thresholds.ThresholdProfile(metrics={"error_turn_rate": thresholds.Limit(max=0.05)})

        # WHEN a run comes in at one turn in ten
        # THEN expect it to fail
        assert [failure.metric for failure in thresholds.failures({"error_turn_rate": 0.1}, given_profile)] \
               == ["error_turn_rate"]

    def test_a_metric_exactly_on_its_limit_passes(self):
        # GIVEN a profile with a limit at each end
        given_profile = thresholds.ThresholdProfile(
            metrics={"style_compliance": thresholds.Limit(min=0.9),
                     "error_turn_rate": thresholds.Limit(max=0.05)})

        # WHEN a run lands exactly on both limits
        # THEN expect it to pass, as the limits are inclusive
        assert thresholds.failures({"style_compliance": 0.9, "error_turn_rate": 0.05}, given_profile) == []

    def test_a_mean_that_lands_on_its_limit_passes_despite_floating_point(self):
        # GIVEN two conversations whose style scores average exactly to the limit
        given_profile = thresholds.ThresholdProfile(metrics={"style_compliance": thresholds.Limit(min=0.9)})
        given_mean = (0.95 + 0.85) / 2
        assert given_mean < 0.9  # the arithmetic really does land a fraction below

        # WHEN the mean is checked
        # THEN expect it to pass, rather than fail for a reason nobody could see in the report
        assert thresholds.failures({"style_compliance": given_mean}, given_profile) == []

    def test_a_metric_with_no_limit_is_reported_but_never_fails_a_run(self):
        # GIVEN a profile that reports the cost of a conversation without limiting it
        given_profile = thresholds.ThresholdProfile(metrics={"tokens_per_conversation": thresholds.Limit()})

        # WHEN a run comes in with a very large number
        # THEN expect nothing to fail
        assert given_profile.metrics["tokens_per_conversation"].is_reported_only
        assert thresholds.failures({"tokens_per_conversation": 1_000_000.0}, given_profile) == []

    def test_a_metric_the_profile_expects_but_the_run_did_not_produce_is_reported_as_missing(self):
        # GIVEN a profile that limits a metric the run does not have
        given_profile = thresholds.ThresholdProfile(metrics={"a_renamed_metric": thresholds.Limit(min=1.0)})

        # WHEN the run's metrics are checked
        # THEN expect the gap to be named, rather than silently passing
        assert thresholds.missing_metrics({"style_compliance": 1.0}, given_profile) == ["a_renamed_metric"]
        assert thresholds.failures({"style_compliance": 1.0}, given_profile) == []

    def test_asking_for_a_profile_that_does_not_exist_fails(self):
        # GIVEN the bundled threshold file
        # WHEN a profile nobody defined is asked for
        # THEN expect it to fail, rather than check a run against no limits at all
        with pytest.raises(ValueError, match="no threshold profile"):
            thresholds.load_profile("a_flow_nobody_wrote_thresholds_for")


class TestTheRoutingTheMetricsAssume:
    """A guard on the one constant the ``no_recommendations`` metric is built on."""

    def test_the_agents_a_flow_may_use_are_the_three_the_director_routes_to(self):
        # GIVEN the agents a session pinned to a flow is allowed to reach
        # THEN expect exactly the welcome, the flow and the farewell, as the director's routing says
        assert AGENTS_A_FLOW_MAY_USE == {"WELCOME_AGENT", "CONVERSATION_FLOW_AGENT", "FAREWELL_AGENT"}
