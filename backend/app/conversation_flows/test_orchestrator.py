# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the orchestrator: the seven stages of a turn, wired together.

The planner, the recorder, the real Interviewer and the real guardrails all run; only the two LLM calls
and the skill linker are doubles, so nothing leaves the process and every run is deterministic.
"""
import pytest

from app.agent.agent_types import AgentInput, AgentOutput, LLMStats
from app.conversation_flows._test_agent_doubles import (
    FakeSkillLinker,
    InterviewerLLMFactory,
    ScriptedExtractor,
    a_conversation_context,
)
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.llm.structured_call import MAX_PARSE_ATTEMPTS
from app.conversation_flows.orchestrator import MAX_CONSECUTIVE_LLM_FAILURES, RETRY_FEEDBACK, ConversationFlowOrchestrator
from app.conversation_flows.protocols import Transcript
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages._test_fixtures import (
    SELF,
    WAGED,
    added,
    fake_extraction,
    make_bundle,
)
from app.conversation_flows.stages.interviewer import LLMInterviewer
from app.conversation_flows.stages.planner import YamlFlowPlanner
from app.conversation_flows.state import (
    AddResponsibilitiesCall,
    ExtractionResult,
    ConversationFlowState,
    TurnTrace,
    InterviewerOutput,
    NextDirective,
)
from app.conversation_memory.conversation_memory_types import ConversationTurn
from app.countries import Country

SESSION_ID = 1
MAX_TURNS = 60
"""A safety net for the scripted conversations below: the lite flow's budget is half of this."""

WASHING_CARS = "Washing cars at a garage"
SELLING_TOMATOES = "Selling tomatoes at the market"


class ScriptedSemanticGuardrails:
    """
    Stands in for the decision model's checks on a draft. It finds the scripted violations in the drafts of depth
    moves, one list per draft, and nothing in any other draft.
    """

    def __init__(self, *depth_violations: list[str], error: str = "") -> None:
        self._depth_violations = list(depth_violations)
        self._error = error
        self.drafts: list[str] = []
        self.answers_seen: list[list[str]] = []
        """The person's answers in the transcript each check was given."""

    async def check(self, *,
                    state: ConversationFlowState,
                    directive: NextDirective,
                    transcript: Transcript,
                    draft: str) -> tuple[list[str], list[LLMStats]]:
        del state
        self.drafts.append(draft)
        self.answers_seen.append([answer for _, answer in transcript])
        found = (self._depth_violations.pop(0)
                 if directive.action == "ASK_DEPTH" and self._depth_violations else [])
        return found, [LLMStats(prompt_token_count=1, response_token_count=0, response_time_in_sec=0.1,
                                model_kind="decision", error=self._error)]


class _Interview:  # pylint: disable=too-many-instance-attributes  # a driver: it holds a whole interview
    """
    Drives a whole interview through the orchestrator, keeping the conversation history as the
    director keeps it, so Stage 1 reads a realistic transcript.
    """

    def __init__(self, bundle: FlowBundle, *,
                 linker: FakeSkillLinker | None = None,
                 llm_factory: InterviewerLLMFactory | None = None,
                 semantic_guardrails: "ScriptedSemanticGuardrails | None" = None) -> None:
        self.bundle = bundle
        self.state = ConversationFlowState.new(SESSION_ID, bundle)
        self.linker = linker or FakeSkillLinker()
        self.extractor = ScriptedExtractor()
        self.llm_factory = llm_factory or InterviewerLLMFactory()
        self.turns: list[ConversationTurn] = []
        self.traces: list[TurnTrace] = []
        self.orchestrator = ConversationFlowOrchestrator(
            bundle=bundle,
            extractor=self.extractor,
            interviewer=LLMInterviewer(bundle, llm_factory=self.llm_factory),
            planner=YamlFlowPlanner(bundle),
            skill_linker=self.linker,
            country_of_user=Country.KENYA,
            semantic_guardrails=semantic_guardrails,
        )

    async def open(self) -> str:
        """Turn 0: the director wakes the agent up with no message from the person."""
        return await self._run(AgentInput(message="", is_artificial=True))

    async def say(self, message: str, extraction: ExtractionResult) -> str:
        """One turn: the person answers and the Extractor reads their answer as ``extraction``."""
        self.extractor.next_result = extraction
        return await self._run(AgentInput(message=message))

    async def run_until_an_experience_is_complete(self) -> None:
        """Answer every question as :meth:`run_to_the_end` does, until the first experience is complete."""
        for turn in range(MAX_TURNS):
            if any(experience.status == "COMPLETE" for experience in self.state.experiences):
                return
            await self._answer(turn)
        raise AssertionError(f"no experience was complete within {MAX_TURNS} turns")

    async def run_to_the_end(self) -> None:
        """Answer every question until the interview closes: depth questions get a task, the rest get nothing."""
        for turn in range(MAX_TURNS):
            if self.state.finished:
                return
            await self._answer(turn)
        raise AssertionError(f"the interview did not close within {MAX_TURNS} turns")

    async def _answer(self, turn: int) -> None:
        """Depth questions get a task, the rest get nothing."""
        directive = self.traces[-1].directive
        if directive.action == "ASK_DEPTH":
            await self.say(f"I did one more thing, number {turn}",
                           fake_extraction(AddResponsibilitiesCall(
                               experience_id=directive.target_experience_id,
                               responsibilities=[f"I did one more thing, number {turn}"])))
        else:
            await self.say("No, that is all", fake_extraction(intent="NO_MORE_INFO"))

    async def _run(self, user_input: AgentInput) -> str:
        message, trace = await self.orchestrator.run_turn(state=self.state,
                                                          user_input=user_input,
                                                          context=a_conversation_context(self.turns))
        self.traces.append(trace)
        self.turns.append(ConversationTurn(
            index=len(self.turns),
            input=user_input,
            output=AgentOutput(message_for_user=message, finished=self.state.finished,
                               agent_response_time_in_sec=0, llm_stats=[])))
        return message


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


@pytest.fixture(name="given_bundle_with_a_fixed_opener", scope="module")
def _given_bundle_with_a_fixed_opener() -> FlowBundle:
    """The lite flow with an opener that is sent verbatim, so only the questions under test reach the model."""
    return make_bundle(opener=make_bundle().flow.config.opener.model_copy(update={"ask_mode": "fixed"}))


class TestAFullInterview:
    """Tests for a whole conversation, from the opener to the closing message."""

    @pytest.mark.asyncio
    async def test_the_lite_flow_runs_to_its_end_and_links_every_experience(self, given_bundle: FlowBundle):
        # GIVEN an interview on the bundled lite flow
        given_interview = _Interview(given_bundle)

        # WHEN it opens
        actual_opener = await given_interview.open()

        # THEN expect the first topic to have been asked, with no budget spent on it
        assert actual_opener
        assert given_interview.state.turn_tracking.questions_used == 0

        # WHEN the person reports two kinds of work and then answers every question to the end
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        await given_interview.say("I also sell tomatoes",
                                  fake_extraction(added(SELLING_TOMATOES, SELF, "I buy stock in the morning")))
        await given_interview.run_to_the_end()

        # THEN expect the interview to have met its goals and closed with the flow's own words
        assert given_interview.state.finished is True
        assert given_interview.state.finish_reason == "all_goals_met"
        assert given_interview.turns[-1].output.message_for_user == given_bundle.flow.config.closing.text

        # AND expect both experiences to be marked PENDING for background linking without blocking the turn
        assert not given_interview.linker.calls
        assert sorted(given_interview.state.pending_skill_experience_ids) == ["exp_0", "exp_1"]
        assert all(experience.skill_linking_status == "PENDING" for experience in given_interview.state.experiences)

        # AND expect every question asked to have been remembered, so Stage 6 can catch a repeat
        assert len(given_interview.state.turn_tracking.previous_questions) == (
            given_interview.state.turn_tracking.questions_used)

    @pytest.mark.asyncio
    async def test_the_transcript_grows_with_the_conversation(self, given_bundle: FlowBundle):
        # GIVEN an interview that has opened
        given_interview = _Interview(given_bundle)
        await given_interview.open()

        # WHEN the person answers twice
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        await given_interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the Extractor to have seen the question each answer replies to, oldest first
        assert given_interview.extractor.user_messages == ["I washed cars at a garage", "That is all"]
        assert [answer for _, answer in given_interview.extractor.transcripts[-1]] == [
            "I washed cars at a garage", "That is all"]
        assert given_interview.extractor.transcripts[-1][0][0] == given_interview.turns[0].output.message_for_user


def _given_bundle_that_links(execution: str, *, trigger: str = "on_experience_complete") -> FlowBundle:
    return make_bundle(milestones={"link_skills": {"trigger": trigger,
                                                   "surface_to_user": True,
                                                   "execution": execution}})


class TestLinkingOnTheClosingTurn:
    """Tests for the last chance an experience gets to have its skills linked."""

    @pytest.mark.asyncio
    async def test_an_experience_whose_linking_failed_is_tried_again_when_the_interview_closes(self):
        # GIVEN an interview on a flow that links during the turn, whose linker is down for the one
        # experience the person reports
        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))
        given_interview = _Interview(_given_bundle_that_links("blocking"), linker=given_linker)
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # WHEN the interview runs to its end
        await given_interview.run_to_the_end()

        # THEN expect it to have been tried again rather than given up on, and the interview to have
        # closed all the same
        assert len([call for call in given_linker.calls if call.experience_title == WASHING_CARS]) > 1
        assert given_interview.state.experiences[0].skills_linked is False
        assert given_interview.state.finished is True


class TestLinkingInTheBackground:
    """Tests for ``execution: background``: the turn leaves the linking to the frontend, except when it closes."""

    async def _given_interview_with_a_complete_experience(self, given_bundle: FlowBundle) -> _Interview:
        given_interview = _Interview(given_bundle)
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        await given_interview.say("I also sell tomatoes",
                                  fake_extraction(added(SELLING_TOMATOES, SELF, "I buy stock in the morning")))
        await given_interview.run_until_an_experience_is_complete()
        assert given_interview.state.finished is False, "the test needs an interview that is still running"
        return given_interview

    @pytest.mark.asyncio
    async def test_a_complete_experience_is_left_to_the_frontend_without_linking_it(self):
        # GIVEN an interview on a flow that links in the background
        # WHEN an experience is complete and the interview goes on
        given_interview = await self._given_interview_with_a_complete_experience(
            _given_bundle_that_links("background"))

        # THEN expect the turn not to have called the linker
        assert not given_interview.linker.calls
        # AND expect the complete experience to have been marked ready for background linking
        actual_complete = [experience.experience_id for experience in given_interview.state.experiences
                           if experience.status == "COMPLETE"]
        assert given_interview.state.pending_skill_experience_ids == actual_complete

    @pytest.mark.asyncio
    async def test_a_complete_experience_is_linked_during_the_turn_when_the_flow_blocks(self):
        # GIVEN an interview on a flow that links during the turn
        # WHEN an experience is complete and the interview goes on
        given_interview = await self._given_interview_with_a_complete_experience(
            _given_bundle_that_links("blocking"))

        # THEN expect the turn to have linked it
        actual_complete = [experience for experience in given_interview.state.experiences
                           if experience.status == "COMPLETE"]
        assert [call.experience_title for call in given_interview.linker.calls] == [
            experience.title for experience in actual_complete]
        assert all(experience.skills_linked for experience in actual_complete)
        # AND expect nothing to be pending background linking
        assert not given_interview.state.pending_skill_experience_ids

    @pytest.mark.asyncio
    async def test_the_closing_turn_leaves_unlinked_experiences_pending_without_blocking(self):
        # GIVEN an interview on a flow that links in the background, whose frontend has not linked anything yet
        given_interview = _Interview(_given_bundle_that_links("background"))
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # WHEN it runs to its end
        await given_interview.run_to_the_end()

        # THEN expect the closing turn NOT to have called the linker inline
        assert not given_interview.linker.calls
        assert given_interview.state.finished is True
        assert given_interview.state.experiences[0].skills_linked is False
        assert given_interview.state.experiences[0].skill_linking_status == "PENDING"
        # AND expect the experience to be pending background linking so the frontend triggers linking
        assert given_interview.state.pending_skill_experience_ids == ["exp_0"]

    @pytest.mark.asyncio
    async def test_circuit_breaker_close_marks_unlinked_experiences_pending_in_background_flow(self):
        # GIVEN a background-linking interview with one unlinked experience that is not yet complete
        given_interview = _Interview(_given_bundle_that_links("background"))
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        assert given_interview.state.experiences[0].skill_linking_status == "NOT_READY"

        # WHEN consecutive LLM failures trigger the circuit breaker and close the interview
        for _ in range(MAX_CONSECUTIVE_LLM_FAILURES):
            await given_interview.say("I also cleaned windows", fake_extraction(is_error_turn=True))

        # THEN expect the interview to close without blocking on the linker
        assert given_interview.state.finished is True
        assert given_interview.state.finish_reason == "error"
        assert not given_interview.linker.calls
        # AND expect the unlinked experience to be marked PENDING for background linking
        assert given_interview.state.pending_skill_experience_ids == ["exp_0"]

    @pytest.mark.asyncio
    async def test_closing_turn_does_not_mark_experiences_pending_when_trigger_is_never(self):
        # GIVEN a background-linking flow whose link_skills trigger is "never"
        given_interview = _Interview(_given_bundle_that_links("background", trigger="never"))
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # WHEN it runs to its end
        await given_interview.run_to_the_end()

        # THEN expect no linker calls and nothing marked pending
        assert given_interview.state.finished is True
        assert not given_interview.linker.calls
        assert not given_interview.state.pending_skill_experience_ids

    @pytest.mark.asyncio
    async def test_circuit_breaker_close_links_unlinked_experiences_inline_when_flow_blocks(self):
        # GIVEN a blocking interview with one unlinked experience
        given_interview = _Interview(_given_bundle_that_links("blocking"))
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # WHEN consecutive LLM failures trigger the circuit breaker
        for _ in range(MAX_CONSECUTIVE_LLM_FAILURES):
            await given_interview.say("I also cleaned windows", fake_extraction(is_error_turn=True))

        # THEN expect the blocking flow to have linked the experience inline on close
        assert given_interview.state.finished is True
        assert [call.experience_title for call in given_interview.linker.calls] == [WASHING_CARS]
        assert given_interview.state.experiences[0].skills_linked is True


class TestTurnZero:
    """Tests for the opening turn, which has no answer to read."""

    @pytest.mark.asyncio
    async def test_the_opener_skips_extraction_and_recording(self, given_bundle: FlowBundle):
        # GIVEN an interview that has not started
        given_interview = _Interview(given_bundle)

        # WHEN it opens
        await given_interview.open()

        # THEN expect no extraction to have been attempted and nothing to have been recorded
        actual_trace = given_interview.traces[0]
        assert actual_trace.extraction is None
        assert actual_trace.record is None
        assert not given_interview.extractor.user_messages
        # AND expect the opener to have been phrased as the flow asks for
        assert actual_trace.directive.action == "ASK_TOPIC"
        assert actual_trace.directive.reason == "opener"


class TestGuardrailRecovery:
    """Tests for what the orchestrator sends when the Interviewer's first draft is not acceptable."""

    @pytest.mark.asyncio
    async def test_a_rejected_draft_is_composed_once_more(self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN an Interviewer whose first draft is empty and whose second one is a proper question
        given_llm = InterviewerLLMFactory(
            answer=lambda call: InterviewerOutput(
                message="" if call == 1 else "What did you do first that day?").model_dump_json())
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm)
        await given_interview.open()

        # WHEN the person answers and the interview reaches an adapted question
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        actual_message = await given_interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the second draft to be what the person reads
        assert actual_message == "What did you do first that day?"
        assert given_llm.call_count == 2
        assert given_interview.traces[-1].guardrail.used_fallback is False

    @pytest.mark.asyncio
    async def test_a_draft_that_is_rejected_twice_falls_back_to_the_flows_own_question(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN an Interviewer that cannot produce a message at all
        given_llm = InterviewerLLMFactory(answer=lambda call: InterviewerOutput(message="").model_dump_json())
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm)
        await given_interview.open()

        # WHEN the interview reaches an adapted question
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        actual_message = await given_interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the flow's own depth fallback, with the experience named in it
        assert actual_message == given_bundle_with_a_fixed_opener.flow.config.depth.fallbacks[0].replace(
            "{title}", WASHING_CARS)
        assert given_interview.traces[-1].guardrail.used_fallback is True
        assert given_llm.call_count == 2


    @pytest.mark.asyncio
    async def test_an_interviewer_call_that_failed_outright_is_not_retried(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN an Interviewer whose model never answers with the schema, as during an outage
        given_llm = InterviewerLLMFactory(answer=lambda call: "Sure, here is a question!")
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm)
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        given_calls_before = given_llm.call_count

        # WHEN the interview reaches an adapted question
        actual_message = await given_interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the flow's own fallback, after the attempts of one call and no second call
        assert actual_message == given_bundle_with_a_fixed_opener.flow.config.depth.fallbacks[0].replace(
            "{title}", WASHING_CARS)
        assert given_interview.traces[-1].guardrail.used_fallback is True
        assert given_llm.call_count - given_calls_before == MAX_PARSE_ATTEMPTS
        # AND expect the turn to count as failed, for the circuit breaker
        assert given_interview.traces[-1].is_error_turn is True


class TestSemanticGuardrails:
    """Tests for the decision model's checks on the drafts the deterministic checks let through."""

    @staticmethod
    async def _reach_an_adapted_question(interview: _Interview) -> str:
        await interview.open()
        await interview.say("I washed cars at a garage",
                            fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        return await interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

    @pytest.mark.asyncio
    async def test_a_draft_that_breaks_a_rule_is_composed_once_more_with_that_rule_spelled_out(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN checks that find the first depth draft in another language, and nothing wrong after that
        given_checks = ScriptedSemanticGuardrails([guardrails.OTHER_LANGUAGE_VIOLATION])
        given_llm = InterviewerLLMFactory()
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm,
                                     semantic_guardrails=given_checks)

        # WHEN the interview reaches an adapted question
        actual_message = await self._reach_an_adapted_question(given_interview)

        # THEN expect the retried draft to be what the person reads
        actual_trace = given_interview.traces[-1]
        assert actual_message == given_checks.drafts[-1]
        assert actual_trace.guardrail.used_fallback is False
        # AND expect the retry to have been told which rule the first draft broke
        assert RETRY_FEEDBACK[guardrails.OTHER_LANGUAGE_VIOLATION] in given_llm.prompts[-1]
        # AND expect the decision calls in the turn's stats
        assert [stats.model_kind for stats in actual_trace.llm_calls].count("decision") == 2
        # AND expect each check to have been given what the person said, up to their latest answer
        assert all(answers[-1] == "That is all" for answers in given_checks.answers_seen)

    @pytest.mark.asyncio
    async def test_a_draft_that_breaks_a_rule_twice_falls_back_to_the_flows_own_question(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN checks that find a paraphrased repeat in both depth drafts
        given_checks = ScriptedSemanticGuardrails([guardrails.PARAPHRASED_REPEAT_VIOLATION],
                                                  [guardrails.PARAPHRASED_REPEAT_VIOLATION])
        given_interview = _Interview(given_bundle_with_a_fixed_opener, semantic_guardrails=given_checks)

        # WHEN the interview reaches an adapted question
        actual_message = await self._reach_an_adapted_question(given_interview)

        # THEN expect the flow's own depth fallback, with the violation recorded
        assert actual_message == given_bundle_with_a_fixed_opener.flow.config.depth.fallbacks[0].replace(
            "{title}", WASHING_CARS)
        assert given_interview.traces[-1].guardrail.used_fallback is True
        assert given_interview.traces[-1].guardrail.violations == [guardrails.PARAPHRASED_REPEAT_VIOLATION]

    @pytest.mark.asyncio
    async def test_a_fixed_move_is_not_checked(self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN checks on every draft
        given_checks = ScriptedSemanticGuardrails()
        given_interview = _Interview(given_bundle_with_a_fixed_opener, semantic_guardrails=given_checks)

        # WHEN the interview opens with a fixed opener
        await given_interview.open()

        # THEN expect no check, as the wording comes from the flow
        assert not given_checks.drafts

    @pytest.mark.asyncio
    async def test_the_closing_text_put_in_place_of_a_closing_that_asks_something_is_not_checked(self):
        # GIVEN a flow with an adapted closing, one topic, no depth phase, and a budget of one question
        given_flow = make_bundle().flow.config
        given_bundle = make_bundle(
            closing=given_flow.closing.model_copy(update={"ask_mode": "adapted"}),
            topics=given_flow.topics[:1],
            depth=given_flow.depth.model_copy(update={"enabled": False}),
            strategy=given_flow.strategy.model_copy(update={"max_questions": 1, "reserve_questions_after_topics": None}))
        # AND an Interviewer that drafts a question every time, the closing included, and checks on every draft
        given_checks = ScriptedSemanticGuardrails()
        given_interview = _Interview(given_bundle, semantic_guardrails=given_checks)
        await given_interview.open()
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # WHEN the person has nothing more to add, with no question left in the budget
        await given_interview.say("That is all", fake_extraction(intent="NO_MORE_INFO"))

        # THEN expect the closing to be the flow's own text, put in place of the drafted question
        assert given_interview.traces[-1].directive.action == "CLOSE"
        assert given_interview.traces[-1].guardrail.message == given_flow.closing.text
        # AND expect that text not to have been checked, as it comes from the flow
        assert given_flow.closing.text not in given_checks.drafts

    @pytest.mark.asyncio
    async def test_a_draft_the_deterministic_checks_rejected_is_not_checked(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN an Interviewer whose first adapted draft is empty, and checks on every draft
        given_llm = InterviewerLLMFactory(
            answer=lambda call: InterviewerOutput(
                message="" if call == 1 else "What did you do first that day?").model_dump_json())
        given_checks = ScriptedSemanticGuardrails()
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm,
                                     semantic_guardrails=given_checks)

        # WHEN the interview reaches an adapted question
        await self._reach_an_adapted_question(given_interview)

        # THEN expect only the retried draft to be checked, not the empty one
        assert given_checks.drafts == ["What did you do first that day?"]

    @pytest.mark.asyncio
    async def test_a_failed_check_lets_the_draft_through_without_counting_as_a_failed_turn(
            self, given_bundle_with_a_fixed_opener: FlowBundle):
        # GIVEN checks whose decision call fails on every draft
        given_checks = ScriptedSemanticGuardrails(error="the decision call timed out after 2.0s")
        given_llm = InterviewerLLMFactory()
        given_interview = _Interview(given_bundle_with_a_fixed_opener, llm_factory=given_llm,
                                     semantic_guardrails=given_checks)

        # WHEN the interview reaches an adapted question
        actual_message = await self._reach_an_adapted_question(given_interview)

        # THEN expect the draft to be sent as it was, with no retry
        assert actual_message == given_checks.drafts[-1]
        assert given_interview.traces[-1].guardrail.used_fallback is False
        # AND expect the turn not to count as failed
        assert given_interview.traces[-1].is_error_turn is False
        assert given_interview.state.turn_tracking.consecutive_llm_failures == 0


class TestTheCircuitBreaker:
    """Tests for closing cleanly when the models keep failing (spec section 6.4)."""

    @pytest.mark.asyncio
    async def test_one_failed_turn_does_not_end_the_interview(self, given_bundle: FlowBundle):
        # GIVEN an interview that has opened
        given_interview = _Interview(given_bundle)
        await given_interview.open()

        # WHEN the Extractor fails on one turn
        await given_interview.say("I washed cars at a garage", fake_extraction(is_error_turn=True))

        # THEN expect the interview to carry on, with the failure counted
        assert given_interview.state.finished is False
        assert given_interview.state.turn_tracking.consecutive_llm_failures == 1

    @pytest.mark.asyncio
    async def test_a_successful_turn_forgets_the_failures_before_it(self, given_bundle: FlowBundle):
        # GIVEN an interview whose last turn failed
        given_interview = _Interview(given_bundle)
        await given_interview.open()
        await given_interview.say("I washed cars at a garage", fake_extraction(is_error_turn=True))

        # WHEN the next turn works
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))

        # THEN expect the count to have been reset
        assert given_interview.state.turn_tracking.consecutive_llm_failures == 0
        assert given_interview.state.finished is False

    @pytest.mark.asyncio
    async def test_too_many_failed_turns_in_a_row_close_the_interview(self, given_bundle: FlowBundle):
        # GIVEN an interview that has opened
        given_interview = _Interview(given_bundle)
        await given_interview.open()

        # WHEN the Extractor fails on every turn
        actual_message = ""
        for _ in range(MAX_CONSECUTIVE_LLM_FAILURES):
            actual_message = await given_interview.say("I washed cars", fake_extraction(is_error_turn=True))

        # THEN expect the interview to close on the flow's closing message, reporting the error
        assert actual_message == given_bundle.flow.config.closing.text
        assert given_interview.state.finished is True
        assert given_interview.state.finish_reason == "error"


class TestTheQuestionBudget:
    """Tests for closing once the flow's budget of questions is spent."""

    @pytest.mark.asyncio
    async def test_the_interview_closes_when_the_budget_runs_out(self):
        # GIVEN a flow with only three questions, whose depth phase would ask far more
        given_bundle = make_bundle(strategy=make_bundle().flow.config.strategy.model_copy(
            update={"max_questions": 3, "reserve_questions_after_topics": None}))
        given_interview = _Interview(given_bundle)
        await given_interview.open()

        # WHEN the person reports work and keeps answering
        await given_interview.say("I washed cars at a garage",
                                  fake_extraction(added(WASHING_CARS, WAGED, "I cleaned the seats")))
        await given_interview.run_to_the_end()

        # THEN expect the interview to have closed on its budget, within it
        assert given_interview.state.finished is True
        assert given_interview.state.finish_reason == "budget_reached"
        assert given_interview.state.turn_tracking.questions_used <= 3

        # AND expect the experience to be marked PENDING for background linking, so no answer is wasted
        assert given_interview.state.experiences[0].skill_linking_status == "PENDING"
        assert given_interview.state.pending_skill_experience_ids == ["exp_0"]
