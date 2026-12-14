# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import (
    BREADTH_FIRST_FLOW_ID,
    make_bundle,
    make_experience,
    make_state,
)
from app.conversation_flows.stages.guardrails import (
    EMPTY_MESSAGE_VIOLATION,
    HARNESS_DEFAULT_BREADTH_FALLBACKS,
    HARNESS_DEFAULT_DEPTH_FALLBACKS,
    REPEATED_QUESTION_VIOLATION,
    fallback_message,
    verify,
)
from app.conversation_flows.state import CurrentTarget, NextDirective

SELF = "SELF_EMPLOYMENT"
A_QUESTION = "What did you do when you were selling tomatoes?"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _given_directive(action: str = "ASK_DEPTH",
                     *,
                     ask_mode: str = "adapted",
                     experience_id: str | None = "exp_0",
                     base_text: str | None = None) -> NextDirective:
    return NextDirective(
        action=action,
        ask_mode=ask_mode,
        target=CurrentTarget(kind="experience", id=experience_id) if experience_id else None,
        base_text=base_text,
        phase="depth",
        reason="depth_new",
        target_experience_id=experience_id,
    )


def _given_state_with_an_experience(bundle: FlowBundle, **kwargs):
    return make_state(bundle, experiences=[make_experience("Selling tomatoes", SELF)], **kwargs)


class TestEmptyMessageCheck:
    """Tests for the first check: the Interviewer must say something."""

    @pytest.mark.parametrize("given_draft", ["", "   ", "\n\t "], ids=["empty", "spaces", "whitespace"])
    def test_a_blank_draft_is_a_violation(self, given_bundle: FlowBundle, given_draft: str):
        # GIVEN a session partway through
        given_state = _given_state_with_an_experience(given_bundle)

        # WHEN the Interviewer returns a blank message
        actual = verify(given_draft, directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect it to be reported as empty, with nothing repaired
        assert actual.violations == [EMPTY_MESSAGE_VIOLATION]
        assert actual.repaired is False
        assert actual.action == "ASK_DEPTH"


class TestQuestionCountCheck:
    """Tests for the second check: one question per message, trimmed in place when there are more."""

    def test_a_single_question_passes_untouched(self, given_bundle: FlowBundle):
        # GIVEN a session partway through
        given_state = _given_state_with_an_experience(given_bundle)

        # WHEN the Interviewer asks exactly one question
        actual = verify(A_QUESTION, directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect the message through as-is
        assert actual.message == A_QUESTION
        assert actual.repaired is False
        assert not actual.violations

    def test_a_second_question_is_trimmed_away(self, given_bundle: FlowBundle):
        # GIVEN a flow that allows one question per message
        given_state = _given_state_with_an_experience(given_bundle)
        assert given_bundle.flow.config.effective_guardrails.max_questions_per_message == 1

        # WHEN the Interviewer asks two
        actual = verify("What did you sell? And who did you sell it to?",
                        directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect everything after the first question mark to be cut, as a repair rather than a violation
        assert actual.message == "What did you sell?"
        assert actual.repaired is True
        assert not actual.violations

    def test_trims_after_the_nth_question_when_the_flow_allows_more_than_one(self, given_bundle: FlowBundle):
        # GIVEN a flow that allows two questions per message
        given_bundle_two = make_bundle(guardrails={
            **given_bundle.flow.config.effective_guardrails.model_dump(), "max_questions_per_message": 2})
        given_state = _given_state_with_an_experience(given_bundle_two)

        # WHEN the Interviewer asks three
        actual = verify("One? Two? Three?",
                        directive=_given_directive(), state=given_state, flow=given_bundle_two.flow.config)

        # THEN expect only the third to be cut
        assert actual.message == "One? Two?"
        assert actual.repaired is True

    def test_no_limit_lets_every_question_through(self, given_bundle: FlowBundle):
        # GIVEN a flow with no limit on questions per message
        given_bundle_unlimited = make_bundle(guardrails={
            **given_bundle.flow.config.effective_guardrails.model_dump(), "max_questions_per_message": None})
        given_state = _given_state_with_an_experience(given_bundle_unlimited)

        # WHEN the Interviewer asks three questions
        actual = verify("One? Two? Three?", directive=_given_directive(),
                        state=given_state, flow=given_bundle_unlimited.flow.config)

        # THEN expect the message through untouched
        assert actual.message == "One? Two? Three?"
        assert actual.repaired is False


class TestRepeatCheck:
    """Tests for the third check: do not ask again what we already asked."""

    def test_a_near_verbatim_repeat_is_a_violation(self, given_bundle: FlowBundle):
        # GIVEN a session that already asked about selling tomatoes
        given_state = _given_state_with_an_experience(given_bundle)
        given_state.turn_tracking.previous_questions = [A_QUESTION]

        # WHEN the Interviewer asks it again with different spacing and case
        actual = verify("  what did you DO when you were selling tomatoes?  ",
                        directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect it to be reported as a repeat
        assert actual.violations == [REPEATED_QUESTION_VIOLATION]

    def test_a_different_question_is_not_a_repeat(self, given_bundle: FlowBundle):
        # GIVEN a session that already asked about selling tomatoes
        given_state = _given_state_with_an_experience(given_bundle)
        given_state.turn_tracking.previous_questions = [A_QUESTION]

        # WHEN the Interviewer asks about something else entirely
        actual = verify("Who helped you at the stall?",
                        directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect no violation
        assert not actual.violations

    def test_the_repeat_check_can_be_turned_off_by_the_flow(self, given_bundle: FlowBundle):
        # GIVEN a flow that does not police repeated questions
        given_bundle_off = make_bundle(guardrails={
            **given_bundle.flow.config.effective_guardrails.model_dump(), "prevent_repeat_questions": False})
        given_state = _given_state_with_an_experience(given_bundle_off)
        given_state.turn_tracking.previous_questions = [A_QUESTION]

        # WHEN the Interviewer repeats a question word for word
        actual = verify(A_QUESTION, directive=_given_directive(),
                        state=given_state, flow=given_bundle_off.flow.config)

        # THEN expect it to pass
        assert not actual.violations


class TestFixedModeSkipsChecks:
    """Tests that text taken verbatim from the YAML is not second-guessed."""

    def test_fixed_text_is_neither_trimmed_nor_flagged_as_a_repeat(self, given_bundle: FlowBundle):
        # GIVEN a session that already asked the flow's unpaid-work question
        given_topic = given_bundle.flow.config.topics[2]
        given_state = _given_state_with_an_experience(given_bundle)
        given_state.turn_tracking.previous_questions = [given_topic.question]
        # AND a fixed directive carrying that same question, which contains several question marks
        given_directive = _given_directive("ASK_TOPIC", ask_mode="fixed", base_text=given_topic.question)

        # WHEN the verbatim YAML text is verified
        actual = verify(given_topic.question, directive=given_directive,
                        state=given_state, flow=given_bundle.flow.config)

        # THEN expect it through untouched
        assert actual.message == given_topic.question
        assert actual.repaired is False
        assert not actual.violations

    def test_fixed_text_is_still_checked_for_being_empty(self, given_bundle: FlowBundle):
        # GIVEN a session partway through
        given_state = _given_state_with_an_experience(given_bundle)

        # WHEN a fixed directive somehow carries no text
        actual = verify("", directive=_given_directive(ask_mode="fixed"),
                        state=given_state, flow=given_bundle.flow.config)

        # THEN expect it to be reported as empty
        assert actual.violations == [EMPTY_MESSAGE_VIOLATION]


class TestBudgetOverride:
    """Tests for the last check: never ask a question we have no budget to hear the answer to."""

    def test_a_question_on_the_last_turn_becomes_the_closing_message(self, given_bundle: FlowBundle):
        # GIVEN a session that has used its whole question budget
        given_state = _given_state_with_an_experience(
            given_bundle, questions_used=given_bundle.flow.config.strategy.max_questions)

        # WHEN the Interviewer still asks a question
        actual = verify(A_QUESTION, directive=_given_directive(),
                        state=given_state, flow=given_bundle.flow.config)

        # THEN expect the flow's closing text instead, and the turn to close
        assert actual.message == given_bundle.flow.config.closing.text
        assert actual.action == "CLOSE"
        assert actual.repaired is True

    def test_a_statement_on_the_last_turn_is_left_alone(self, given_bundle: FlowBundle):
        # GIVEN a session that has used its whole question budget
        given_state = _given_state_with_an_experience(
            given_bundle, questions_used=given_bundle.flow.config.strategy.max_questions)

        # WHEN the message does not ask anything
        actual = verify("Thank you for telling me about your work.",
                        directive=_given_directive("CLOSE"), state=given_state, flow=given_bundle.flow.config)

        # THEN expect it through unchanged
        assert actual.message == "Thank you for telling me about your work."
        assert actual.action == "CLOSE"


class TestFallbackMessage:
    """Tests for the message the orchestrator sends when the Interviewer cannot produce a good one."""

    def test_a_depth_fallback_names_the_experience(self, given_bundle: FlowBundle):
        # GIVEN a session asking depth questions about selling tomatoes
        given_state = _given_state_with_an_experience(given_bundle)

        # WHEN a fallback is needed
        actual = fallback_message(directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect the flow's first depth fallback, with the title filled in
        assert actual == given_bundle.flow.config.depth.fallbacks[0].replace("{title}", "Selling tomatoes")
        assert "{title}" not in actual

    def test_a_used_fallback_is_skipped_for_the_next_one(self, given_bundle: FlowBundle):
        # GIVEN a session that has already been sent the first depth fallback
        given_state = _given_state_with_an_experience(given_bundle)
        given_first = given_bundle.flow.config.depth.fallbacks[0].replace("{title}", "Selling tomatoes")
        given_state.turn_tracking.previous_questions = [given_first]

        # WHEN a fallback is needed again
        actual = fallback_message(directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect the second one
        assert actual == given_bundle.flow.config.depth.fallbacks[1].replace("{title}", "Selling tomatoes")

    def test_the_last_fallback_is_reused_once_they_have_all_been_sent(self, given_bundle: FlowBundle):
        # GIVEN a session that has been sent every depth fallback
        given_state = _given_state_with_an_experience(given_bundle)
        given_state.turn_tracking.previous_questions = [
            text.replace("{title}", "Selling tomatoes") for text in given_bundle.flow.config.depth.fallbacks]

        # WHEN a fallback is needed again
        actual = fallback_message(directive=_given_directive(), state=given_state, flow=given_bundle.flow.config)

        # THEN expect the last one rather than nothing at all
        assert actual == given_bundle.flow.config.depth.fallbacks[-1].replace("{title}", "Selling tomatoes")

    def test_falls_back_to_the_harness_defaults_when_the_flow_sets_none(self, given_bundle: FlowBundle):
        # GIVEN a flow whose depth block has no fallbacks of its own
        given_bundle_bare = make_bundle(depth={**given_bundle.flow.config.depth.model_dump(), "fallbacks": None})
        given_state = _given_state_with_an_experience(given_bundle_bare)

        # WHEN a depth fallback is needed
        actual = fallback_message(directive=_given_directive(), state=given_state,
                                  flow=given_bundle_bare.flow.config)

        # THEN expect the harness default, with the title filled in
        assert actual == HARNESS_DEFAULT_DEPTH_FALLBACKS[0].replace("{title}", "Selling tomatoes")

    def test_a_breadth_fallback_comes_from_the_breadth_block(self):
        # GIVEN a breadth-first flow partway through its breadth phase
        given_bundle = make_bundle(BREADTH_FIRST_FLOW_ID)
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="ASK_BREADTH", ask_mode="adapted",
                                        target=CurrentTarget(kind="breadth"), phase="breadth", reason="breadth")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the flow's first breadth fallback
        assert actual == given_bundle.flow.config.breadth.fallbacks[0]

    def test_a_breadth_flow_without_fallbacks_uses_the_harness_defaults(self):
        # GIVEN a breadth-first flow whose breadth block has no fallbacks of its own
        given_loaded = make_bundle(BREADTH_FIRST_FLOW_ID)
        given_bundle = make_bundle(BREADTH_FIRST_FLOW_ID,
                                   breadth={**given_loaded.flow.config.breadth.model_dump(), "fallbacks": None})
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="ASK_BREADTH", ask_mode="adapted",
                                        target=CurrentTarget(kind="breadth"), phase="breadth", reason="breadth")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the harness default
        assert actual == HARNESS_DEFAULT_BREADTH_FALLBACKS[0]

    def test_closing_always_falls_back_to_the_flows_closing_text(self, given_bundle: FlowBundle):
        # GIVEN a session being closed
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="CLOSE", ask_mode="fixed", target=CurrentTarget(kind="closing"),
                                        base_text=given_bundle.flow.config.closing.text,
                                        phase="closing", reason="all_goals_met")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the flow's closing text
        assert actual == given_bundle.flow.config.closing.text

    def test_a_topic_question_falls_back_to_its_own_yaml_text(self, given_bundle: FlowBundle):
        # GIVEN a session asking the first topic, which has no phase fallbacks
        given_topic = given_bundle.flow.config.topics[0]
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="ASK_TOPIC", ask_mode="fixed",
                                        target=CurrentTarget(kind="topic", id=given_topic.id),
                                        base_text=given_topic.question, phase="discovery", reason="topic_unasked")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the topic's own question
        assert actual == given_topic.question

    def test_a_directive_with_no_text_at_all_falls_back_to_closing(self, given_bundle: FlowBundle):
        # GIVEN a clarification directive, which carries no YAML text and has no phase fallbacks
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="CLARIFY_TYPE", ask_mode="adapted",
                                        target=CurrentTarget(kind="unknown_type", id="exp_0"),
                                        phase="discovery", reason="clarify_unknown")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the closing text, so the session always has something to say
        assert actual == given_bundle.flow.config.closing.text

    def test_the_title_is_left_blank_when_the_target_experience_is_gone(self, given_bundle: FlowBundle):
        # GIVEN a depth directive pointing at an experience that was merged away
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = _given_directive(experience_id="exp_99")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the fallback to still be usable, with an empty title
        assert actual == given_bundle.flow.config.depth.fallbacks[0].replace("{title}", "")

    def test_a_depth_directive_without_a_target_still_returns_a_fallback(self, given_bundle: FlowBundle):
        # GIVEN a depth directive that names no experience at all
        given_state = _given_state_with_an_experience(given_bundle)
        given_directive = NextDirective(action="ASK_DEPTH", ask_mode="adapted", target=None,
                                        phase="depth", reason="depth_new")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state, flow=given_bundle.flow.config)

        # THEN expect the fallback with an empty title
        assert actual == given_bundle.flow.config.depth.fallbacks[0].replace("{title}", "")

    def test_a_blank_question_is_never_treated_as_a_repeat(self, given_bundle: FlowBundle):
        # GIVEN a flow with no depth block and a session that has asked a question before
        given_bundle_no_depth = make_bundle(depth=None, strategy={
            **given_bundle.flow.config.strategy.model_dump(), "order": "by_topic"})
        given_state = _given_state_with_an_experience(given_bundle_no_depth)
        given_state.turn_tracking.previous_questions = [A_QUESTION]
        # AND a directive whose text is blank
        given_directive = _given_directive("ASK_TOPIC", base_text="")

        # WHEN a fallback is needed
        actual = fallback_message(directive=given_directive, state=given_state,
                                  flow=given_bundle_no_depth.flow.config)

        # THEN expect the closing text, because the directive had nothing of its own to say
        assert actual == given_bundle_no_depth.flow.config.closing.text
