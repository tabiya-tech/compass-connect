# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for what the decision model of the guardrails (Stage 6) is sent."""
from pathlib import Path

import pytest

from app.conversation_flows._test_doubles import SNAPSHOTS_DIR_NAME, assert_matches_snapshot, load_bundle
from app.conversation_flows.config.schemas import GuardrailsConfig
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages._test_fixtures import SELF, make_bundle, make_experience, make_state
from app.conversation_flows.stages.prompts import guardrails_decision_input, interviewer_prompt
from app.conversation_flows.state import CurrentTarget, DirectiveAction, ConversationFlowState, NextDirective

SNAPSHOT_PATH = Path(__file__).parent / SNAPSHOTS_DIR_NAME / "guardrails_decision_preamble_compass_lite_kenya_en.txt"

A_DRAFT = "What did you do to get the stall ready each morning?"
A_PREVIOUS_QUESTION = "What work have you done for pay?"
A_LANGUAGE = "English"
A_TITLE = "Selling tomatoes at the market"
A_RECORDED_TASK = "I weighed the tomatoes"
AN_ANSWER_WITH_A_LOCAL_TERM = "I did mjengo work on Saturdays."
A_TRANSCRIPT = [(A_PREVIOUS_QUESTION, AN_ANSWER_WITH_A_LOCAL_TERM)]


def _directive(action: DirectiveAction = "ASK_DEPTH", *,
               base_text: str | None = None,
               is_rephrase: bool = False,
               experience_id: str | None = None) -> NextDirective:
    return NextDirective(action=action,
                         ask_mode="adapted",
                         target=CurrentTarget(kind="experience", id=experience_id, is_rephrase=is_rephrase),
                         base_text=base_text,
                         phase="depth",
                         reason="given",
                         target_experience_id=experience_id)


def _state(*, previous_questions: tuple[str, ...] = (A_PREVIOUS_QUESTION,)) -> ConversationFlowState:
    state = make_state(make_bundle(), experiences=[make_experience(A_TITLE, SELF, responsibilities=[A_RECORDED_TASK])])
    state.turn_tracking.previous_questions = list(previous_questions)
    return state


def _asked(directive: NextDirective, *,
           state: ConversationFlowState | None = None,
           guardrails_config: GuardrailsConfig = GuardrailsConfig()) -> list[str]:
    """The ids of the questions asked about a draft of ``directive``."""
    return [question.id for question in guardrails_decision_input.questions(state=state or _state(),
                                                                             directive=directive,
                                                                             guardrails_config=guardrails_config,
                                                                             language=A_LANGUAGE)]


class TestBuildPreamble:
    """Tests for the session-static text sent ahead of every decision call's context."""

    def test_builds_the_approved_preamble_for_the_bundled_flow_and_region(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the preamble is built
        actual_preamble = guardrails_decision_input.build_preamble(given_bundle)

        # THEN expect the approved preamble
        assert_matches_snapshot(actual_preamble, snapshot_path=SNAPSHOT_PATH)

    def test_names_the_language_the_interviewer_is_told_to_write_in(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the preamble is built
        actual_preamble = guardrails_decision_input.build_preamble(given_bundle)

        # THEN expect it to name the Interviewer's language
        assert interviewer_prompt.language_of(given_bundle.region_context.config) in actual_preamble


class TestBuildContext:
    """Tests for the per-draft context the questions are asked about."""

    def test_holds_the_move_the_target_experience_the_previous_questions_what_the_person_said_and_the_draft(self):
        # GIVEN a session with one experience and one question already asked
        given_state = _state()
        given_experience = given_state.experiences[0]
        # AND a depth move about that experience
        given_directive = _directive(experience_id=given_experience.experience_id)

        # WHEN the context is built
        actual_context = guardrails_decision_input.build_context(state=given_state, directive=given_directive,
                                                                 transcript=A_TRANSCRIPT, draft=A_DRAFT)

        # THEN expect the move, the experience and what is recorded about it, the questions asked, what the person
        # said, then the draft
        for given_part in (given_directive.action, given_experience.title, A_RECORDED_TASK, A_PREVIOUS_QUESTION,
                           AN_ANSWER_WITH_A_LOCAL_TERM):
            assert given_part in actual_context
        assert actual_context.endswith(A_DRAFT)

    def test_holds_the_canonical_wording_of_the_move(self):
        # GIVEN a topic move with its canonical wording
        given_directive = _directive("ASK_TOPIC", base_text="What work have you done for yourself?")

        # WHEN the context is built
        actual_context = guardrails_decision_input.build_context(state=_state(), directive=given_directive,
                                                                 transcript=A_TRANSCRIPT, draft=A_DRAFT)

        # THEN expect the canonical wording to be in it
        assert given_directive.base_text in actual_context

    def test_holds_only_the_persons_side_of_the_transcript(self):
        # GIVEN a transcript whose interviewer question was never recorded as a previous question
        given_interviewer_message = "Tell me about your weekends."
        given_transcript = [(given_interviewer_message, AN_ANSWER_WITH_A_LOCAL_TERM)]

        # WHEN the context is built
        actual_context = guardrails_decision_input.build_context(state=_state(previous_questions=()),
                                                                 directive=_directive(),
                                                                 transcript=given_transcript, draft=A_DRAFT)

        # THEN expect what the person said, so a local term they used first can be told apart
        assert AN_ANSWER_WITH_A_LOCAL_TERM in actual_context
        # AND expect the interviewer's side of the transcript to be left out
        assert given_interviewer_message not in actual_context

    def test_says_nothing_about_the_person_before_they_have_answered(self):
        # GIVEN the opener, with no answer yet
        given_transcript = [("", "")]

        # WHEN the context is built
        actual_context = guardrails_decision_input.build_context(state=_state(previous_questions=()),
                                                                 directive=_directive(),
                                                                 transcript=given_transcript, draft=A_DRAFT)

        # THEN expect no block about what the person said
        assert "# What the person has said" not in actual_context


class TestQuestions:
    """Tests for which rules a draft is checked against."""

    def test_every_question_is_a_yes_no_question_named_after_its_violation(self):
        # GIVEN a depth move, with every rule turned on
        given_directive = _directive(experience_id="exp_0")

        # WHEN the questions are built
        actual_questions = guardrails_decision_input.questions(state=_state(), directive=given_directive,
                                                               guardrails_config=GuardrailsConfig(),
                                                               language=A_LANGUAGE)

        # THEN expect one question per rule, each named after the violation it finds
        assert [question.id for question in actual_questions] == [guardrails.OTHER_LANGUAGE_VIOLATION,
                                                                  guardrails.PARAPHRASED_REPEAT_VIOLATION,
                                                                  guardrails.SEVERAL_QUESTIONS_VIOLATION,
                                                                  guardrails.DEPTH_OFF_TARGET_VIOLATION]
        # AND expect the language question to name the language
        assert A_LANGUAGE in actual_questions[0].question

    @pytest.mark.parametrize("given_action, given_base_text, expected_violation", [
        ("CLOSE", None, guardrails.CLOSE_ASKS_SOMETHING_VIOLATION),
        ("ASK_TOPIC", "What work have you done for yourself?", guardrails.TOPIC_SCOPE_CHANGED_VIOLATION),
        ("CLARIFY_TYPE", None, guardrails.CLARIFY_ASKS_MORE_THAN_TYPE_VIOLATION),
        ("ASK_DEPTH", None, guardrails.DEPTH_OFF_TARGET_VIOLATION),
    ])
    def test_checks_the_rule_of_the_move(self, given_action: DirectiveAction, given_base_text: str | None,
                                         expected_violation: str):
        # GIVEN a move with a rule of its own
        given_directive = _directive(given_action, base_text=given_base_text)

        # WHEN the questions are built
        actual_asked = _asked(given_directive)

        # THEN expect its rule to be checked
        assert expected_violation in actual_asked

    @pytest.mark.parametrize("given_action", ["ASK_TOPIC_FOLLOW_UP", "ASK_BREADTH"])
    def test_a_move_without_a_rule_of_its_own_is_checked_only_against_the_general_rules(
            self, given_action: DirectiveAction):
        # GIVEN a move with no rule of its own
        given_directive = _directive(given_action)

        # WHEN the questions are built
        actual_asked = _asked(given_directive)

        # THEN expect only the general rules
        assert actual_asked == [guardrails.OTHER_LANGUAGE_VIOLATION, guardrails.PARAPHRASED_REPEAT_VIOLATION,
                                guardrails.SEVERAL_QUESTIONS_VIOLATION]

    def test_a_topic_move_without_canonical_wording_has_no_scope_to_keep(self):
        # GIVEN a topic move with no canonical wording
        given_directive = _directive("ASK_TOPIC", base_text=None)

        # WHEN the questions are built
        actual_asked = _asked(given_directive)

        # THEN expect its scope not to be checked
        assert guardrails.TOPIC_SCOPE_CHANGED_VIOLATION not in actual_asked

    def test_a_closing_is_not_checked_for_several_questions(self):
        # GIVEN a closing move, whose own rule is that it asks nothing at all
        given_directive = _directive("CLOSE")

        # WHEN the questions are built
        actual_asked = _asked(given_directive)

        # THEN expect no question-count check
        assert guardrails.SEVERAL_QUESTIONS_VIOLATION not in actual_asked

    def test_the_question_count_allows_what_the_guidance_of_the_move_asks_for(self):
        # GIVEN a clarification whose guidance asks for two things in one question
        given_directive = _directive("CLARIFY_TYPE").model_copy(update={
            "guidance_override": "Ask whether the person was paid and whose business it was."})

        # WHEN the questions are built
        actual_questions = guardrails_decision_input.questions(state=_state(), directive=given_directive,
                                                               guardrails_config=GuardrailsConfig(),
                                                               language=A_LANGUAGE)

        # THEN expect the question-count check to leave out what the guidance asks for
        actual_count_check = next(question for question in actual_questions
                                  if question.id == guardrails.SEVERAL_QUESTIONS_VIOLATION)
        assert "beyond what the guidance for this move asks for" in actual_count_check.question

    def test_the_question_count_of_a_move_without_guidance_allows_nothing_more(self):
        # GIVEN a depth move with no guidance of its own
        given_directive = _directive()

        # WHEN the questions are built
        actual_questions = guardrails_decision_input.questions(state=_state(), directive=given_directive,
                                                               guardrails_config=GuardrailsConfig(),
                                                               language=A_LANGUAGE)

        # THEN expect the question-count check to say nothing about guidance
        actual_count_check = next(question for question in actual_questions
                                  if question.id == guardrails.SEVERAL_QUESTIONS_VIOLATION)
        assert "guidance" not in actual_count_check.question

    def test_repeats_are_not_checked_when_the_flow_allows_them(self):
        # GIVEN a flow that does not prevent repeated questions
        given_config = GuardrailsConfig(prevent_repeat_questions=False)

        # WHEN the questions are built
        actual_asked = _asked(_directive(), guardrails_config=given_config)

        # THEN expect no repeat check
        assert guardrails.PARAPHRASED_REPEAT_VIOLATION not in actual_asked

    def test_repeats_are_not_checked_before_anything_was_asked(self):
        # GIVEN a session where nothing was asked yet
        given_state = _state(previous_questions=())

        # WHEN the questions are built
        actual_asked = _asked(_directive(), state=given_state)

        # THEN expect no repeat check
        assert guardrails.PARAPHRASED_REPEAT_VIOLATION not in actual_asked

    def test_repeats_are_not_checked_on_a_rephrase(self):
        # GIVEN a move that asks the last question again in simpler words, on purpose
        given_directive = _directive(is_rephrase=True)

        # WHEN the questions are built
        actual_asked = _asked(given_directive)

        # THEN expect no repeat check
        assert guardrails.PARAPHRASED_REPEAT_VIOLATION not in actual_asked

    @pytest.mark.parametrize("given_max_questions", [None, 2], ids=["no_limit", "two"])
    def test_several_questions_are_checked_only_when_the_flow_allows_one(self, given_max_questions: int | None):
        # GIVEN a flow that allows more than one question per message
        given_config = GuardrailsConfig(max_questions_per_message=given_max_questions)

        # WHEN the questions are built
        actual_asked = _asked(_directive(), guardrails_config=given_config)

        # THEN expect no question-count check
        assert guardrails.SEVERAL_QUESTIONS_VIOLATION not in actual_asked
