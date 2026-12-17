# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 1, which reads the turn's inputs and changes nothing."""
from app.agent.agent_types import AgentInput
from app.conversation_flows._test_harness_doubles import a_conversation_context, a_turn
from app.conversation_flows.stages._test_fixtures import WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.stages.gather_context import gather_context

A_WELCOME = "Hello! I am Compass."
A_TOPIC_QUESTION = "What work have you done for someone else for pay?"
A_DEPTH_QUESTION = "What did you do to get the cars clean?"


def _given_state():
    """A session partway through: the harness has asked a question."""
    return make_state(make_bundle(), experiences=[make_experience("Washing cars", WAGED)])


def _given_new_state():
    """A session the harness has not said anything in yet."""
    return make_state(make_bundle(), phase="opener", last_assistant_message=None)


class TestGatherContext:
    """Tests for the context a turn runs on."""

    def test_the_opening_turn_has_no_answer_to_read(self):
        # GIVEN a session the harness has not said anything in yet
        given_state = _given_new_state()

        # WHEN the director wakes the agent up with its silence message
        actual = gather_context(state=given_state,
                                user_input=AgentInput(message="(silence)", is_artificial=True),
                                context=a_conversation_context([]))

        # THEN expect the turn to be the opener, with nothing to extract from
        assert actual.is_opener is True
        assert actual.user_message == ""
        assert not actual.transcript

    def test_the_first_message_from_the_person_opens_the_flow_when_the_phase_transition_is_inline(self):
        # GIVEN a session the harness has not said anything in yet
        given_state = _given_new_state()

        # WHEN the first turn the harness gets is the person's reply to the welcome, because the director
        # hands over to it inline, without its silence message
        actual = gather_context(state=given_state,
                                user_input=AgentInput(message="I am ready"),
                                context=a_conversation_context([]))

        # THEN expect the turn to be the opener, so the flow still introduces itself
        assert actual.is_opener is True
        assert actual.user_message == ""

    def test_a_message_from_the_person_is_not_an_opening_turn_once_the_flow_has_started(self):
        # GIVEN a session the harness has already asked a question in
        given_state = _given_state()

        # WHEN the person says something, even the word the director uses
        actual = gather_context(state=given_state,
                                user_input=AgentInput(message="(silence)"),
                                context=a_conversation_context([]))

        # THEN expect it to be read as an answer
        assert actual.is_opener is False
        assert actual.user_message == "(silence)"

    def test_the_transcript_pairs_each_question_with_the_answer_it_got(self):
        # GIVEN a conversation that opened with a welcome and asked about paid work
        given_turns = [
            a_turn(0, user_message="", is_artificial=True, assistant_message=A_WELCOME),
            a_turn(1, user_message="I am ready", is_artificial=False, assistant_message=A_TOPIC_QUESTION),
        ]

        # WHEN the person answers the topic question
        actual = gather_context(state=_given_state(),
                                user_input=AgentInput(message="I washed cars at a garage"),
                                context=a_conversation_context(given_turns))

        # THEN expect every question to sit next to the answer it got, the latest one last
        assert actual.transcript == [
            (A_WELCOME, "I am ready"),
            (A_TOPIC_QUESTION, "I washed cars at a garage"),
        ]

    def test_the_messages_around_a_phase_transition_become_one_question(self):
        # GIVEN a conversation where the director's artificial turn sits between two Compass messages
        given_turns = [
            a_turn(0, user_message="I am ready", is_artificial=False, assistant_message=A_WELCOME),
            a_turn(1, user_message="(silence)", is_artificial=True, assistant_message=A_TOPIC_QUESTION),
        ]

        # WHEN the person answers
        actual = gather_context(state=_given_state(),
                                user_input=AgentInput(message="I washed cars at a garage"),
                                context=a_conversation_context(given_turns))

        # THEN expect the artificial turn to be left out, and both messages to be the question answered
        assert actual.transcript == [
            ("", "I am ready"),
            (f"{A_WELCOME}\n\n{A_TOPIC_QUESTION}", "I washed cars at a garage"),
        ]

    def test_the_state_before_the_turn_is_a_copy_the_turn_cannot_change(self):
        # GIVEN a session with one experience
        given_state = _given_state()

        # WHEN the context is gathered and the turn goes on to record something
        actual = gather_context(state=given_state,
                                user_input=AgentInput(message="I also cleaned the windows"),
                                context=a_conversation_context([]))
        given_state.experiences[0].responsibilities.append("I cleaned the windows")

        # THEN expect the snapshot to still show the session as the turn found it
        assert actual.state_before.experiences[0].responsibilities == []
