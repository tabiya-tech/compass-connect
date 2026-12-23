# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the decision model's prompt and questions of the Extractor (Stage 2)."""
from pathlib import Path

from app.conversation_flows._test_doubles import (
    A_RECORDED_TASK,
    A_TRANSCRIPT,
    AN_ANSWER,
    AN_EXPERIENCE_TITLE,
    SNAPSHOTS_DIR_NAME,
    assert_matches_snapshot,
    load_bundle,
    state_with_one_experience,
)
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE
from app.conversation_flows.stages.prompts import extractor_decision_prompt, extractor_prompt
from app.conversation_flows.state import CurrentTarget

SNAPSHOT_PATH = Path(__file__).parent / SNAPSHOTS_DIR_NAME / "extractor_decision_preamble_compass_lite_kenya_en.txt"


class TestBuildPreamble:
    """Tests for the session-static text sent ahead of every decision call's context."""

    def test_builds_the_approved_preamble_for_the_bundled_flow_and_region(self):
        # GIVEN the bundled lite flow for Kenya
        given_bundle = load_bundle()

        # WHEN the preamble is built
        actual_preamble = extractor_decision_prompt.build_preamble(given_bundle)

        # THEN expect the approved preamble
        assert_matches_snapshot(actual_preamble, snapshot_path=SNAPSHOT_PATH)

    def test_tells_the_types_apart_and_explains_local_terms_as_the_extractor_does(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the preamble and the Extractor's system prompt are built
        actual_preamble = extractor_decision_prompt.build_preamble(given_bundle)
        extractor_system_prompt = extractor_prompt.build_system_prompt(given_bundle)

        # THEN expect both to hold the type rules and the local terms with the very same text
        for shared_section in (extractor_prompt.render_disambiguation_rules(given_bundle.experience_types.config),
                               extractor_prompt.render_region(given_bundle.region_context.config)):
            assert shared_section in actual_preamble
            assert shared_section in extractor_system_prompt

    def test_leaves_what_each_option_means_to_its_question(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the preamble is built
        actual_preamble = extractor_decision_prompt.build_preamble(given_bundle)

        # THEN expect no intent or type description in it, as each question carries them
        given_descriptions = [*extractor_prompt.INTENT_DESCRIPTIONS.values(),
                              *(experience_type.description
                                for experience_type in given_bundle.experience_types.config.types)]
        for given_description in given_descriptions:
            assert given_description not in actual_preamble


class TestBuildContext:
    """Tests for the per-turn context the questions are asked about."""

    def test_holds_the_transcript_the_ledger_the_target_and_the_latest_answer(self):
        # GIVEN a session with one experience, whose last question asked about a topic
        given_state = state_with_one_experience(responsibilities=[A_RECORDED_TASK])
        given_topic_id = load_bundle().flow.config.topic_ids[0]
        given_state.turn_tracking.current_target = CurrentTarget(kind="topic", id=given_topic_id)

        # WHEN the context is built
        actual_context = extractor_decision_prompt.build_context(state=given_state, conversation=A_TRANSCRIPT,
                                                                 user_message=AN_ANSWER)

        # THEN expect the recorded experience and its task
        assert AN_EXPERIENCE_TITLE in actual_context
        assert A_RECORDED_TASK in actual_context
        # AND expect the topic the last question asked about
        assert given_topic_id in actual_context
        # AND expect it to end with the latest answer
        assert actual_context.endswith(AN_ANSWER)


class TestQuestions:
    """Tests for the questions the decision model is asked."""

    def test_the_gate_asks_for_every_intent_and_whether_there_is_work_to_record(self):
        # WHEN the gate questions are built
        actual_intent_question, actual_records_work_question = extractor_decision_prompt.gate_questions()

        # THEN expect every intent the Extractor knows to be an option
        assert actual_intent_question.options == tuple(extractor_prompt.INTENT_DESCRIPTIONS)
        # AND expect a yes/no question about work to record
        assert actual_records_work_question.id == extractor_decision_prompt.RECORDS_WORK_QUESTION_ID

    def test_a_type_question_offers_the_types_of_the_pinned_specs_and_unknown(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN the type question for an experience is built
        actual_question = extractor_decision_prompt.type_question(question_id="given_id", title=AN_EXPERIENCE_TITLE,
                                                                  bundle=given_bundle)

        # THEN expect the declared types as the options, then UNKNOWN for an answer that does not say which
        assert actual_question.options == (*given_bundle.experience_types.config.type_ids, UNKNOWN_EXPERIENCE_TYPE)
        # AND expect every option to be described
        assert set(actual_question.descriptions) == set(actual_question.options)
        # AND expect the question to name the experience
        assert AN_EXPERIENCE_TITLE in actual_question.question
