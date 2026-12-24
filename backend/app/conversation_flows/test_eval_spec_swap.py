# pylint: disable=missing-function-docstring  # test names describe each test
"""
Deterministic evaluation of the ticket's "changing the spec file changes the conversation" criterion.

Product owns the YAML. These tests copy the bundled lite flow into a temporary folder, change one
thing in it, and run the very same scripted jobseeker through the very same harness code. What moves
is the conversation, and only in the way the change asks for. Nothing here imports anything the other
evaluations do not already import: the point is that no Python changes when the spec does.
"""
import shutil
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from app.conversation_flows._test_eval_support import ScriptedInterview
from app.conversation_flows.config.loader import SPECS_DIR, FlowBundle, load_flow_bundle
from app.conversation_flows.stages._test_fixtures import LITE_FLOW_ID, REGION_CONTEXT_ID, UNPAID_TOPIC, make_bundle
from app.conversation_flows.test_eval_lite_trace import a_jobseeker_with_several_jobs

SpecChange = Callable[[dict[str, Any]], None]


def given_the_lite_flow_with(tmp_path: Path, change: SpecChange) -> FlowBundle:
    """
    The bundled specs copied into ``tmp_path``, with ``change`` applied to the lite flow's YAML.

    The copy is what a product change looks like in review: the same file, edited. Loading it goes
    through the real loader and the real validation, so a change that breaks an invariant fails here.
    """
    specs_dir = tmp_path / "specs"
    shutil.copytree(SPECS_DIR, specs_dir)
    flow_path = specs_dir / "flows" / f"{LITE_FLOW_ID}.yaml"

    spec = yaml.safe_load(flow_path.read_text(encoding="utf-8"))
    change(spec)
    flow_path.write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")

    return load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID, specs_dir=specs_dir)


async def an_interview_of_someone_with_several_jobs(bundle: FlowBundle) -> ScriptedInterview:
    """The same jobseeker as the trace evaluation, run through ``bundle``."""
    return await ScriptedInterview(bundle, a_jobseeker_with_several_jobs()).run()


class TestChangingTheSpecChangesTheConversation:
    """Tests that one edit to the YAML moves the conversation, with no change to the harness."""

    @pytest.mark.asyncio
    async def test_dropping_a_topic_stops_the_orchestrator_asking_about_it(self, tmp_path: Path):
        # GIVEN the lite flow with its unpaid topic removed
        def drop_the_unpaid_topic(spec: dict[str, Any]) -> None:
            spec["topics"] = [topic for topic in spec["topics"] if topic["id"] != UNPAID_TOPIC]

        given_bundle = given_the_lite_flow_with(tmp_path, drop_the_unpaid_topic)

        # WHEN someone with work under all three topics is interviewed
        actual_interview = await an_interview_of_someone_with_several_jobs(given_bundle)

        # THEN expect the unpaid topic never to be asked, and the other two to be asked as before
        assert UNPAID_TOPIC not in {row.target for row in actual_interview.trace}
        assert actual_interview.state.topic_coverage.keys() == {"paid_for_someone_else", "own_account"}

        # AND expect the work they would have reported under it never to be collected
        assert len(actual_interview.state.experiences) == 2

        # AND expect the interview still to close cleanly
        assert actual_interview.state.finished
        assert actual_interview.state.finish_reason == "all_goals_met"

    @pytest.mark.asyncio
    async def test_a_smaller_question_budget_closes_the_interview_early(self, tmp_path: Path):
        # GIVEN the lite flow with a budget of six questions instead of thirty
        given_budget = 6

        def shrink_the_budget(spec: dict[str, Any]) -> None:
            spec["strategy"]["max_questions"] = given_budget

        given_bundle = given_the_lite_flow_with(tmp_path, shrink_the_budget)

        # WHEN someone with more work than six questions can cover is interviewed
        actual_interview = await an_interview_of_someone_with_several_jobs(given_bundle)

        # THEN expect the interview to close because the budget ran out, not because it was done
        assert actual_interview.state.finished
        assert actual_interview.state.finish_reason == "budget_reached"
        assert actual_interview.state.turn_tracking.questions_used == given_budget

        # AND expect it to be much shorter than the same interview under the bundled spec
        actual_unchanged = await an_interview_of_someone_with_several_jobs(make_bundle())
        assert len(actual_interview.trace) < len(actual_unchanged.trace)

    @pytest.mark.asyncio
    async def test_rewording_a_fixed_question_changes_what_the_person_is_asked(self, tmp_path: Path):
        # GIVEN the lite flow whose own-account question, which is asked verbatim, has been reworded
        given_question = "What have you sold or made on your own to bring in money?"

        def reword_the_own_account_topic(spec: dict[str, Any]) -> None:
            spec["topics"][1]["question"] = given_question

        given_bundle = given_the_lite_flow_with(tmp_path, reword_the_own_account_topic)

        # WHEN someone is interviewed
        actual_interview = await an_interview_of_someone_with_several_jobs(given_bundle)

        # THEN expect the new wording to have reached the person, and the old wording never to
        assert any(given_question in message for message in actual_interview.messages)
        assert not any(make_bundle().flow.config.topics[1].question in message
                       for message in actual_interview.messages)

        # AND expect the shape of the conversation to be untouched by a rewording
        actual_unchanged = await an_interview_of_someone_with_several_jobs(make_bundle())
        assert actual_interview.actions == actual_unchanged.actions

    @pytest.mark.asyncio
    async def test_turning_depth_off_leaves_a_discovery_only_interview(self, tmp_path: Path):
        # GIVEN the lite flow with its depth phase switched off
        def turn_depth_off(spec: dict[str, Any]) -> None:
            spec["depth"]["enabled"] = False

        given_bundle = given_the_lite_flow_with(tmp_path, turn_depth_off)

        # WHEN someone with work under all three topics is interviewed
        actual_interview = await an_interview_of_someone_with_several_jobs(given_bundle)

        # THEN expect no depth question at all
        assert "ASK_DEPTH" not in actual_interview.actions

        # AND expect their work still to be collected and linked to skills, with no responsibilities
        assert len(actual_interview.state.experiences) == 3
        assert all(experience.skills_linked for experience in actual_interview.state.experiences)
        assert all(not experience.responsibilities for experience in actual_interview.state.experiences)

        # AND expect the interview to close cleanly, well inside the budget
        assert actual_interview.state.finish_reason == "all_goals_met"
        assert actual_interview.state.turn_tracking.questions_used < \
               actual_interview.state.turn_tracking.max_questions


class TestTheOrchestratorItselfDoesNotChange:
    """A guard on the point of the exercise: the code under all of this is the same code."""

    @pytest.mark.asyncio
    async def test_the_unchanged_copied_spec_gives_the_conversation_the_bundled_one_gives(self, tmp_path: Path):
        # GIVEN the bundled specs copied, with nothing changed
        given_bundle = given_the_lite_flow_with(tmp_path, lambda spec: None)

        # WHEN the same jobseeker is interviewed through the copy and through the bundled spec
        actual_copied = await an_interview_of_someone_with_several_jobs(given_bundle)
        actual_bundled = await an_interview_of_someone_with_several_jobs(make_bundle())

        # THEN expect the two conversations to be the same, turn for turn
        assert [row.as_dict() for row in actual_copied.trace] == [row.as_dict() for row in actual_bundled.trace]
        assert actual_copied.messages == actual_bundled.messages
