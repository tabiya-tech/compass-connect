# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the Extractor's prompt (Stage 2)."""
from pathlib import Path

from app.conversation_flows._test_doubles import (
    A_RECORDED_TASK,
    AN_EXPERIENCE_ID,
    AN_EXPERIENCE_TITLE,
    SNAPSHOTS_DIR_NAME,
    assert_matches_snapshot,
    load_bundle,
    state_with_one_experience,
    with_flow_overrides,
    with_region_overrides,
)
from app.conversation_flows.stages.prompts import extractor_prompt, transcript
from app.conversation_flows.state import CurrentTarget

SNAPSHOT_PATH = Path(__file__).parent / SNAPSHOTS_DIR_NAME / "extractor_system_prompt_compass_lite_kenya_en.txt"

A_TRANSCRIPT = [
    ("What work have you done for someone else for pay?", "I washed cars at a garage in town."),
    ("What did you do there?", "I cleaned the seats and the windows."),
]
"""Two turns, so the test can check that only the latest answer is pointed at."""


def _given_state():
    """A session with one experience and one task already recorded."""
    return state_with_one_experience(responsibilities=[A_RECORDED_TASK])


class TestBuildSystemPrompt:
    """Tests for the Extractor's session-static system prompt."""

    def test_builds_the_approved_prompt_for_the_bundled_flow_and_region(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect the approved prompt
        assert_matches_snapshot(actual_prompt, snapshot_path=SNAPSHOT_PATH)

    def test_is_the_same_on_every_turn_of_a_session(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the system prompt is built again, as it is on each turn
        first_prompt = extractor_prompt.build_system_prompt(given_bundle)
        second_prompt = extractor_prompt.build_system_prompt(load_bundle())

        # THEN expect the same text, so a provider can serve it from its prefix cache
        assert first_prompt == second_prompt

    def test_does_not_carry_the_interview_style_rules(self):
        # GIVEN the bundled lite flow, which has style rules for the Interviewer
        given_bundle = load_bundle()
        assert given_bundle.flow.config.guidance.style_rules

        # WHEN the Extractor's system prompt is built
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect none of them in it: how a question is worded must not reach how an answer is read
        for style_rule in given_bundle.flow.config.guidance.style_rules:
            assert style_rule not in actual_prompt

    def test_carries_every_experience_type_the_spec_declares(self):
        # GIVEN the bundled experience types
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect each type and its description, and the reserved unknown type
        for experience_type in given_bundle.experience_types.config.types:
            assert experience_type.id in actual_prompt
            assert experience_type.description in actual_prompt
        assert "UNKNOWN" in actual_prompt

    def test_carries_every_topic_the_flow_declares(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the system prompt is built
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect each topic's id and label
        for topic in given_bundle.flow.config.topics:
            assert topic.id in actual_prompt
            assert topic.label in actual_prompt

    def test_changes_when_a_topic_question_changes(self):
        # GIVEN the bundled lite flow and the same flow with one topic relabelled
        given_bundle = load_bundle()
        relabelled_topics = (replace_topic_label(given_bundle, "a brand new label"),
                             *given_bundle.flow.config.topics[1:])
        given_changed_bundle = with_flow_overrides(given_bundle, topics=relabelled_topics)

        # WHEN the system prompt is built from each
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)
        actual_changed_prompt = extractor_prompt.build_system_prompt(given_changed_bundle)

        # THEN expect the prompt to follow the spec, with no prompt code change
        assert actual_prompt != actual_changed_prompt
        assert "a brand new label" in actual_changed_prompt

    def test_changes_when_a_glossary_entry_changes(self):
        # GIVEN the bundled region context and the same one with an extra local term
        given_bundle = load_bundle()
        given_changed_bundle = with_region_overrides(
            given_bundle,
            glossary={**given_bundle.region_context.config.glossary, "Mgema": "Palm wine tapper."})

        # WHEN the system prompt is built from each
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)
        actual_changed_prompt = extractor_prompt.build_system_prompt(given_changed_bundle)

        # THEN expect the prompt to follow the spec, with no prompt code change
        assert actual_prompt != actual_changed_prompt
        assert "Palm wine tapper." in actual_changed_prompt

    def test_leaves_out_the_topics_of_a_flow_that_has_none(self):
        # GIVEN a flow with no topics at all
        given_bundle = load_bundle()
        given_bundle = with_flow_overrides(given_bundle,
                                           topics=(),
                                           opener={"ask_mode": "adapted", "question": "What work have you done?"})

        # WHEN the system prompt is built
        actual_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect no topics section rather than an empty one
        assert "# Topics" not in actual_prompt


class TestBuildUserMessage:
    """Tests for the Extractor's per-turn user message."""

    def test_puts_the_transcript_before_the_ledger(self):
        # GIVEN a session partway through an interview
        given_state = _given_state()

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect the static transcript first and the changing ledger last, so the prefix stays stable
        assert actual_message.index("I washed cars at a garage in town.") < actual_message.index(AN_EXPERIENCE_ID)

    def test_names_the_latest_answer_so_only_it_is_extracted_from(self):
        # GIVEN a session whose transcript has two answers
        given_state = _given_state()

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect it to point at the second one by the label the transcript gives it
        assert "Person (answer 2)" in actual_message

    def test_renders_what_is_already_recorded_so_it_is_not_recorded_twice(self):
        # GIVEN a session with one experience and one task recorded
        given_state = _given_state()

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect the experience, its id and its tasks to be in it
        assert AN_EXPERIENCE_ID in actual_message
        assert AN_EXPERIENCE_TITLE in actual_message
        assert A_RECORDED_TASK in actual_message
        # AND expect the topic coverage of every topic of the flow
        for topic_id in given_state.topic_coverage:
            assert topic_id in actual_message

    def test_renders_the_details_that_are_recorded_and_no_others(self):
        # GIVEN a session with one experience whose company and timeline are known
        given_state = _given_state()
        given_state.experiences[0].company = "City Garage"
        given_state.experiences[0].timeline = "2019 to 2021"

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect both to be shown with the experience, and nothing about the location
        assert "(company: City Garage | timeline: 2019 to 2021)" in actual_message
        assert "location:" not in actual_message

    def test_names_the_topic_the_last_question_asked_about(self):
        # GIVEN a session whose last question asked about the first topic of the flow
        given_state = _given_state()
        given_topic_id = load_bundle().flow.config.topics[0].id
        given_state.turn_tracking.current_target = CurrentTarget(kind="topic", id=given_topic_id)

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="No, none.")

        # THEN expect the topic to be named, so a "no, none" is marked against the right one
        actual_target_block = actual_message.split("# What the last question asked about")[1]
        assert f"`{given_topic_id}`" in actual_target_block.split("# Your task")[0]

    def test_names_the_experience_the_last_question_asked_about(self):
        # GIVEN a session whose last question asked what the person did in the recorded experience
        given_state = _given_state()
        given_state.turn_tracking.current_target = CurrentTarget(kind="experience", id=AN_EXPERIENCE_ID)

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect the experience to be named by its id and title, so the tasks are added to it
        actual_target_block = actual_message.split("# What the last question asked about")[1].split("# Your task")[0]
        assert AN_EXPERIENCE_ID in actual_target_block
        assert AN_EXPERIENCE_TITLE in actual_target_block

    def test_leaves_out_the_target_block_when_the_last_question_asked_about_nothing_in_particular(self):
        # GIVEN a session with no current target
        given_state = _given_state()
        given_state.turn_tracking.current_target = None

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect no target block
        assert "# What the last question asked about" not in actual_message

    def test_leaves_out_the_target_block_when_the_target_experience_is_gone(self):
        # GIVEN a session whose current target is an experience that is no longer recorded
        given_state = _given_state()
        given_state.turn_tracking.current_target = CurrentTarget(kind="experience", id="exp_missing")

        # WHEN the user message is built
        actual_message = extractor_prompt.build_user_message(state=given_state,
                                                             conversation=A_TRANSCRIPT,
                                                             user_message="I cleaned the seats and the windows.")

        # THEN expect no target block rather than a dangling id
        assert "# What the last question asked about" not in actual_message


def replace_topic_label(bundle, label: str):
    """The flow's first topic with a different label."""
    return bundle.flow.config.topics[0].model_copy(update={"label": label})


class TestRenderTranscript:
    """
    Tests for the numbered transcript, which both LLM stages put first in their user message.

    It is tested here because the Extractor is the stage that has to point at one of its lines.
    """

    def test_numbers_the_answers_in_the_order_they_were_given(self):
        # GIVEN a conversation of two question-and-answer pairs
        given_transcript = A_TRANSCRIPT

        # WHEN it is rendered
        actual_text = transcript.render(given_transcript)

        # THEN expect each question and each numbered answer, oldest first
        assert actual_text.splitlines() == [
            "Interviewer: What work have you done for someone else for pay?",
            "Person (answer 1): I washed cars at a garage in town.",
            "Interviewer: What did you do there?",
            "Person (answer 2): I cleaned the seats and the windows.",
        ]

    def test_grows_only_at_the_end_as_the_conversation_goes_on(self):
        # GIVEN a conversation and the same conversation with one more pair
        given_transcript = A_TRANSCRIPT
        given_longer_transcript = [*A_TRANSCRIPT, ("And what else?", "Nothing else.")]

        # WHEN each is rendered
        actual_text = transcript.render(given_transcript)
        actual_longer_text = transcript.render(given_longer_transcript)

        # THEN expect the earlier turns to render exactly as before, so a provider can cache the prefix
        assert actual_longer_text.startswith(actual_text)

    def test_says_so_when_there_is_nothing_yet(self):
        # GIVEN a conversation that has not started
        # WHEN it is rendered
        actual_text = transcript.render([])

        # THEN expect it to say so, rather than render nothing at all
        assert actual_text == transcript.EMPTY_TRANSCRIPT

    def test_cuts_the_oldest_turns_of_a_conversation_over_the_safety_ceiling(self):
        # GIVEN a conversation of one more turn than the ceiling allows
        given_transcript = [(f"Question {turn}?", f"Answer {turn}.")
                            for turn in range(transcript.MAX_TRANSCRIPT_TURNS + 1)]

        # WHEN it is rendered
        actual_text = transcript.render(given_transcript)

        # THEN expect the oldest turn to be gone, and the cut to be visible
        assert "Answer 0." not in actual_text
        assert actual_text.startswith(transcript.TRUNCATION_NOTICE)
        # AND expect the answers that are left to keep the numbers they had, so the latest is still the highest
        assert f"Person (answer {len(given_transcript)}): Answer {transcript.MAX_TRANSCRIPT_TURNS}." in actual_text

    def test_names_the_latest_answer_the_way_the_transcript_labels_it(self):
        # GIVEN a conversation of two answers
        given_transcript = A_TRANSCRIPT

        # WHEN the label of its latest answer is asked for
        actual_label = transcript.latest_answer_label(given_transcript)

        # THEN expect the label of the line the Extractor must read
        assert actual_label == "Person (answer 2)"
        assert f"{actual_label}:" in transcript.render(given_transcript)
