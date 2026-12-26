# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the planner step that moves the turn tracking on to the chosen directive."""
import pytest

from app.conversation_flows._test_doubles import AN_EXPERIENCE_ID, adapted_directive, load_bundle, state_with_one_experience
from app.conversation_flows.stages.planner.apply import apply_directive
from app.conversation_flows.state import CurrentTarget


class TestContinuesExperience:
    """Tests for telling the Interviewer whether a move stays on the experience of the previous question."""

    @pytest.mark.parametrize("given_previous_target, expected_continues", [
        (CurrentTarget(kind="experience", id=AN_EXPERIENCE_ID), True),
        (CurrentTarget(kind="unknown_type", id=AN_EXPERIENCE_ID), True),
        (CurrentTarget(kind="experience", id="exp_1"), False),
        (CurrentTarget(kind="topic_follow_up", id="own_account"), False),
        (None, False),
    ], ids=["depth_on_it", "clarified_its_type", "another_experience", "topic_follow_up", "no_target"])
    def test_a_depth_move_continues_the_experience_the_previous_question_was_about(
            self, given_previous_target: CurrentTarget | None, expected_continues: bool):
        # GIVEN a session whose previous question had some target
        given_state = state_with_one_experience()
        given_state.turn_tracking.current_target = given_previous_target
        # AND a depth move about the first experience
        given_directive = adapted_directive(action="ASK_DEPTH")

        # WHEN the turn moves on to it
        actual_plan = apply_directive(given_state, given_directive, load_bundle().flow.config)

        # THEN expect the move to say whether it stays on the same experience
        assert actual_plan.directive.continues_experience is expected_continues
