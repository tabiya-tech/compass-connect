# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the journey phases a session may start in.

This is what decides whether a returning person is sent straight to preference elicitation. A session
pinned to a conversation flow never is: the flow has no preferences, no matching and no recommendations.
"""
from app.application_state import ApplicationState
from app.conversations.phase_data import CONVERSATION_ALLOWED_PHASES, allowed_phases_for
from app.conversations.phase_state_machine import JourneyPhase, PhaseDataStatus, determine_start_phase

SESSION_ID = 1
A_CONVERSATION_FLOW_ID = "compass_lite"


class TestAllowedPhasesFor:
    """Tests for which phases a session is allowed to start in."""

    def test_a_legacy_session_may_start_at_skills_or_preferences(self):
        # GIVEN a session that runs no conversation flow
        given_state = ApplicationState.new_state(session_id=SESSION_ID)

        # WHEN the allowed phases are read
        actual_phases = allowed_phases_for(given_state)

        # THEN expect the phases the conversation has always allowed
        assert actual_phases == CONVERSATION_ALLOWED_PHASES

    def test_a_session_with_a_conversation_flow_may_only_start_at_skills(self):
        # GIVEN a session pinned to a conversation flow
        given_state = ApplicationState.new_state(session_id=SESSION_ID,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)

        # WHEN the allowed phases are read
        actual_phases = allowed_phases_for(given_state)

        # THEN expect skills elicitation, and nothing after it
        assert list(actual_phases) == [JourneyPhase.SKILLS_ELICITATION]

    def test_a_session_with_a_conversation_flow_that_has_skills_already_does_not_skip_to_preferences(self):
        # GIVEN a session pinned to a conversation flow that has already elicited skills
        given_state = ApplicationState.new_state(session_id=SESSION_ID,
                                                 conversation_flow_id=A_CONVERSATION_FLOW_ID)
        given_data = PhaseDataStatus(has_skills_elicitation=True)

        # WHEN the phase to start in is decided
        actual_phase = determine_start_phase(given_data, allowed_phases=allowed_phases_for(given_state))

        # THEN expect it to stay on skills elicitation, where a legacy session would skip to preferences
        assert actual_phase == JourneyPhase.SKILLS_ELICITATION
        assert determine_start_phase(given_data, allowed_phases=CONVERSATION_ALLOWED_PHASES) == (
            JourneyPhase.PREFERENCE_ELICITATION)
