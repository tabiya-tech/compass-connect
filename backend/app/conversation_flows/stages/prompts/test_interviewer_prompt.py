# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the Interviewer's prompt (Stage 5)."""
from pathlib import Path
from typing import get_args

from app.conversation_flows._test_doubles import (
    A_RECORDED_TASK,
    A_TOPIC_QUESTION,
    A_TRANSCRIPT,
    AN_EXPERIENCE_TITLE,
    SNAPSHOTS_DIR_NAME,
    adapted_directive,
    assert_matches_snapshot,
    load_bundle,
    state_with_one_experience,
    with_flow_overrides,
    with_region_overrides,
)
from app.conversation_flows.state import CurrentTarget, DirectiveAction
from app.conversation_flows.stages.planner import YamlFlowPlanner
from app.conversation_flows.stages.prompts import interviewer_prompt

SNAPSHOT_PATH = Path(__file__).parent / SNAPSHOTS_DIR_NAME / "interviewer_system_prompt_compass_lite_kenya_en.txt"


def _given_state():
    """A session with one experience recorded and one question already asked."""
    return state_with_one_experience(responsibilities=[A_RECORDED_TASK], previous_questions=[A_TOPIC_QUESTION])


def _depth_directive(**overrides):
    """A depth move with guidance attached, as the planner builds it."""
    return adapted_directive(guidance_override="Ask about a part of the work not covered yet.", **overrides)


class TestBuildSystemPrompt:
    """Tests for the Interviewer's session-static system prompt."""

    def test_builds_the_approved_prompt_for_the_bundled_flow_and_region(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect the approved prompt
        assert_matches_snapshot(actual_prompt, snapshot_path=SNAPSHOT_PATH)

    def test_is_the_same_on_every_turn_of_a_session(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the system prompt is built again, as it is on each turn
        first_prompt = interviewer_prompt.build_system_prompt(given_bundle)
        second_prompt = interviewer_prompt.build_system_prompt(load_bundle())

        # THEN expect the same text, so a provider can serve it from its prefix cache
        assert first_prompt == second_prompt

    def test_carries_the_style_guidance_of_the_flow(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect who it is talking to and how it should write
        assert given_bundle.flow.config.guidance.audience in actual_prompt
        for style_rule in given_bundle.flow.config.guidance.style_rules:
            assert style_rule in actual_prompt

    def test_carries_the_voice_of_the_region(self):
        # GIVEN the bundled region context
        given_bundle = load_bundle()
        given_region = given_bundle.region_context.config

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect the locale, the region and its framing
        assert given_region.locale in actual_prompt
        assert given_region.region in actual_prompt
        assert given_region.cultural_framing in actual_prompt

    def test_pins_every_message_to_the_language_of_the_locale(self):
        # GIVEN the bundled region context, whose locale is en-KE
        given_bundle = load_bundle()
        assert given_bundle.region_context.config.locale == "en-KE"

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect every message, the opener included, to be pinned to the full locale, Kenyan English
        assert "Write every message, the opening one included, only in English, with en-KE spelling." \
               in actual_prompt
        assert "Never write a greeting, a word or a sentence in another language spoken in Kenya" in actual_prompt

    def test_carries_the_guardrails_the_reply_will_be_checked_against(self):
        # GIVEN the bundled lite flow, which allows one question per message and forbids repeats
        given_bundle = load_bundle()
        given_guardrails = given_bundle.flow.config.effective_guardrails
        assert given_guardrails.max_questions_per_message == 1
        assert given_guardrails.prevent_repeat_questions

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect both limits to be stated, so the model is told what Stage 6 will enforce
        assert "at most 1 question" in actual_prompt
        assert "Never ask a question you have already asked" in actual_prompt

    def test_asks_for_messages_that_do_not_sound_like_the_earlier_ones(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect it to rule out repeating the wording of a message, and not only its question
        assert "Do not start with the same words" in actual_prompt
        assert "Do not reuse the sentence pattern" in actual_prompt

    def test_describes_every_move_the_planner_can_choose(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)

        # THEN expect a description of each action a directive can carry
        for action in get_args(DirectiveAction):
            assert action in actual_prompt
            assert interviewer_prompt.ACTION_GUIDE[action] in actual_prompt

    def test_changes_when_a_style_rule_changes(self):
        # GIVEN the bundled lite flow and the same flow with an extra style rule
        given_bundle = load_bundle()
        given_changed_bundle = with_flow_overrides(
            given_bundle,
            guidance={**given_bundle.flow.config.guidance.model_dump(),
                      "style_rules": (*given_bundle.flow.config.guidance.style_rules, "Never use the word 'leverage'.")})

        # WHEN the system prompt is built from each
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)
        actual_changed_prompt = interviewer_prompt.build_system_prompt(given_changed_bundle)

        # THEN expect the prompt to follow the spec, with no prompt code change
        assert actual_prompt != actual_changed_prompt
        assert "Never use the word 'leverage'." in actual_changed_prompt

    def test_changes_when_a_glossary_entry_changes(self):
        # GIVEN the bundled region context and the same one with an extra local term
        given_bundle = load_bundle()
        given_changed_bundle = with_region_overrides(
            given_bundle,
            glossary={**given_bundle.region_context.config.glossary, "Mgema": "Palm wine tapper."})

        # WHEN the system prompt is built from each
        actual_prompt = interviewer_prompt.build_system_prompt(given_bundle)
        actual_changed_prompt = interviewer_prompt.build_system_prompt(given_changed_bundle)

        # THEN expect the prompt to follow the spec, with no prompt code change
        assert actual_prompt != actual_changed_prompt
        assert "Palm wine tapper." in actual_changed_prompt


class TestBuildUserMessage:
    """Tests for the Interviewer's per-turn user message."""

    def test_puts_the_transcript_before_the_directive(self):
        # GIVEN a session partway through an interview
        given_state = _given_state()

        # WHEN the user message is built
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT)

        # THEN expect the static transcript first and the changing directive last
        assert actual_message.index("I washed cars at a garage in town.") < actual_message.index("ASK_DEPTH")

    def test_carries_the_move_and_the_guidance_for_it(self):
        # GIVEN a session partway through an interview
        given_state = _given_state()

        # WHEN the user message is built for a depth move
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT)

        # THEN expect the action and the guidance the flow attached to it
        assert "ASK_DEPTH" in actual_message
        assert "Ask about a part of the work not covered yet." in actual_message

    def test_carries_the_canonical_wording_of_a_move_that_has_one(self):
        # GIVEN a session and a move that carries the flow's own question
        given_state = _given_state()
        given_directive = _depth_directive(action="ASK_TOPIC",
                                           base_text="What have you done on your own to earn money?")

        # WHEN the user message is built
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=given_directive,
                                                               conversation=A_TRANSCRIPT)

        # THEN expect that wording to be offered to the model
        assert "What have you done on your own to earn money?" in actual_message

    def test_carries_the_target_experience_and_what_is_already_known_about_it(self):
        # GIVEN a session with one experience that already has a task recorded
        given_state = _given_state()

        # WHEN the user message is built for a move about it
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT)

        # THEN expect its title and its tasks, so the question does not ask for them again
        assert AN_EXPERIENCE_TITLE in actual_message
        assert A_RECORDED_TASK in actual_message

    def test_tells_the_model_to_rephrase_when_the_person_asked_what_the_question_means(self):
        # GIVEN a session and a move the planner marked as a rephrase
        given_state = _given_state()
        given_directive = _depth_directive(action="ASK_TOPIC",
                                           target=CurrentTarget(kind="topic", id="own_account", is_rephrase=True))

        # WHEN the user message is built
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=given_directive,
                                                               conversation=A_TRANSCRIPT)

        # THEN expect it to be told to say the same thing more simply rather than to move on
        assert "This is a rephrase" in actual_message

    def test_asks_for_a_friendly_welcome_only_on_the_opening_move(self):
        # GIVEN the opening move of the bundled lite flow, as the planner builds it
        given_state = state_with_one_experience()
        given_opener = YamlFlowPlanner(load_bundle()).plan_opener(given_state)

        # WHEN the user message is built for it, and for a later move
        actual_opening = interviewer_prompt.build_user_message(state=given_state, directive=given_opener,
                                                               conversation=[])
        actual_later = interviewer_prompt.build_user_message(state=given_state, directive=_depth_directive(),
                                                             conversation=A_TRANSCRIPT)

        # THEN expect only the opening one to be asked to greet the person
        assert "friendly greeting" in actual_opening
        assert "friendly greeting" not in actual_later

    def test_asks_to_name_the_experience_when_the_interview_turns_to_it(self):
        # GIVEN a session whose previous question was about something else
        given_state = _given_state()
        given_directive = _depth_directive(continues_experience=False)

        # WHEN the user message is built for a depth move
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=given_directive,
                                                               conversation=A_TRANSCRIPT)

        # THEN expect the model to be told to name the experience
        assert "Name it clearly" in actual_message
        assert "Carry on naturally" not in actual_message

    def test_asks_not_to_introduce_the_experience_again_while_the_interview_stays_on_it(self):
        # GIVEN a session whose previous question was about the same experience
        given_state = _given_state()
        given_directive = _depth_directive(continues_experience=True)

        # WHEN the user message is built for a depth move
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=given_directive,
                                                               conversation=A_TRANSCRIPT)

        # THEN expect the model to be told to carry on without introducing it again
        assert "Carry on naturally" in actual_message
        assert "Name it clearly" not in actual_message

    def test_lists_the_questions_already_asked(self):
        # GIVEN a session that has already asked a question
        given_state = _given_state()

        # WHEN the user message is built
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT)

        # THEN expect that question to be listed, so the model does not ask it again
        assert A_TOPIC_QUESTION in actual_message

    def test_carries_the_reason_a_previous_attempt_was_rejected(self):
        # GIVEN a session partway through an interview
        given_state = _given_state()

        # WHEN the user message is built for a retry
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT,
                                                               retry_feedback="You asked two questions at once.")

        # THEN expect the model to be told what went wrong
        assert "You asked two questions at once." in actual_message

    def test_leaves_out_the_retry_block_when_this_is_the_first_attempt(self):
        # GIVEN a session partway through an interview
        given_state = _given_state()

        # WHEN the user message is built without any feedback
        actual_message = interviewer_prompt.build_user_message(state=given_state,
                                                               directive=_depth_directive(),
                                                               conversation=A_TRANSCRIPT)

        # THEN expect no mention of a rejected attempt
        assert "rejected" not in actual_message
