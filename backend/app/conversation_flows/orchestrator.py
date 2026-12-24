"""
The conversation flow orchestrator: one turn, seven stages (spec section 3).

:class:`ConversationFlowOrchestrator` is the only place that knows the order of the stages. Each stage stays
unaware of the others: Stage 2 extracts, Stage 4 plans, Stage 5 phrases, Stage 6 checks, and none of
them call each other. That is what lets every one of them be unit-tested on its own, and it is why
this file has no flow knowledge of its own: everything it decides comes from the pinned bundle.

The orchestrator holds no session state. One instance can run every session that pinned the same
specs; the state is passed in and updated in place.
"""
import logging

from app.agent.agent_types import AgentInput, LLMStats
from app.agent.skill_linker.linker import ISkillLinker
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import FlowConfig
from app.conversation_flows.protocols import Extractor, FlowPlanner, Interviewer, SemanticGuardrails, Transcript
from app.conversation_flows.skills import link_experiences
from app.conversation_flows.stages import guardrails
from app.conversation_flows.stages.commit import commit
from app.conversation_flows.stages.gather_context import TurnContext, gather_context
from app.conversation_flows.stages.record import record
from app.conversation_flows.state import (
    FinishReason,
    GuardrailResult,
    ConversationFlowState,
    TurnTrace,
    NextDirective,
    PlanResult,
)
from app.conversation_memory.conversation_memory_types import ConversationContext
from app.countries import Country

MAX_CONSECUTIVE_LLM_FAILURES = 2
"""How many turns in a row may fail on an LLM before the interview is closed cleanly (spec section 6.4)."""

ERROR_FINISH_REASON: FinishReason = "error"

RETRY_FEEDBACK: dict[str, str] = {
    guardrails.EMPTY_MESSAGE_VIOLATION: "Your previous answer was empty. Write the message itself, nothing else.",
    guardrails.REPEATED_QUESTION_VIOLATION:
        "You already asked that question, almost word for word. Ask about something you have not asked about yet.",
    guardrails.PARAPHRASED_REPEAT_VIOLATION:
        "You already asked that question in other words. Ask about something you have not asked about yet.",
    guardrails.OTHER_LANGUAGE_VIOLATION:
        "Part of your previous answer was in another language. Write the whole message in the language you were "
        "given, using a local term only if the person used it first.",
    guardrails.SEVERAL_QUESTIONS_VIOLATION:
        "Your previous answer asked for more than one thing. Ask for one thing only.",
    guardrails.CLOSE_ASKS_SOMETHING_VIOLATION:
        "Your previous answer asked the person something, but this move ends the conversation. Thank them and "
        "close without asking or inviting anything.",
    guardrails.TOPIC_SCOPE_CHANGED_VIOLATION:
        "Your previous answer did not ask everything the canonical wording asks about. Keep all of it.",
    guardrails.CLARIFY_ASKS_MORE_THAN_TYPE_VIOLATION:
        "Your previous answer asked about more than what kind of work it was. Ask only that.",
    guardrails.DEPTH_OFF_TARGET_VIOLATION:
        "Your previous answer asked about another experience, or about a task already recorded. Ask about a "
        "part of this experience that is not recorded yet.",
}
"""What the Interviewer is told on a retry, per violation Stage 6 found."""


class ConversationFlowOrchestrator:  # pylint: disable=too-many-instance-attributes  # one attribute per stage it wires
    """Runs one turn of a flow-driven interview."""

    def __init__(self, *,  # pylint: disable=too-many-arguments  # keyword-only: one per stage it wires
                 bundle: FlowBundle,
                 extractor: Extractor,
                 interviewer: Interviewer,
                 planner: FlowPlanner,
                 skill_linker: ISkillLinker,
                 country_of_user: Country,
                 semantic_guardrails: SemanticGuardrails | None = None,
                 logger: logging.Logger | None = None) -> None:
        """
        :param bundle: The pinned specs this orchestrator runs. Every stage reads the same one.
        :param extractor: Stage 2.
        :param interviewer: Stage 5.
        :param planner: Stage 4.
        :param skill_linker: The linker the ``link_skills`` milestone calls.
        :param country_of_user: The country skills are linked for.
        :param semantic_guardrails: The second pass of Stage 6, on drafts the deterministic checks let through.
            ``None`` runs the deterministic checks only.
        :param logger: Where the turn trace is logged.
        """
        self._bundle = bundle
        self._flow = bundle.flow.config
        self._extractor = extractor
        self._interviewer = interviewer
        self._planner = planner
        self._skill_linker = skill_linker
        self._country_of_user = country_of_user
        self._semantic_guardrails = semantic_guardrails
        self._logger = logger or logging.getLogger(__name__)

    @property
    def _links_in_background(self) -> bool:
        return self._flow.milestones.link_skills.execution == "background"

    async def run_turn(self, *,
                       state: ConversationFlowState,
                       user_input: AgentInput,
                       context: ConversationContext) -> tuple[str, TurnTrace]:
        """
        Run one turn and return the message for the person.

        :param state: The session state, updated in place. It is persisted by the caller.
        :param user_input: The message the person sent, or the director's artificial opener.
        :param context: The conversation so far.
        :return: The message to send, and the turn's trace.
        """
        trace = TurnTrace()

        # Stage 1
        turn = gather_context(state=state, user_input=user_input, context=context)

        # Stages 2, 3 and 4
        plan, extraction_stats = await self._understand_and_plan(state=state, turn=turn, trace=trace)
        llm_calls: list[LLMStats] = list(extraction_stats)
        trace.directive = plan.directive

        # The link_skills milestone (spec section 4.2). The planner names the experiences; the call is here,
        # because the planner is pure and this is I/O. In the background, the frontend links them with a
        # request of its own, so neither mid-conversation turns nor the closing turn block on linking.
        if self._links_in_background:
            for experience_id in plan.experiences_to_link:
                experience = state.find_experience(experience_id)
                if experience is not None and experience.skill_linking_status == "NOT_READY":
                    experience.skill_linking_status = "PENDING"
        else:
            llm_calls += await link_experiences(state, plan.experiences_to_link,
                                                skill_linker=self._skill_linker,
                                                country_of_user=self._country_of_user)

        # Stages 5 and 6
        guardrail_result, compose_stats, interviewer_failed = await self._compose_and_verify(
            state=state, directive=plan.directive, transcript=turn.transcript)
        llm_calls += compose_stats
        trace.is_error_turn = trace.is_error_turn or interviewer_failed

        guardrail_result, finish_reason = self._apply_circuit_breaker(state=state,
                                                                      is_error_turn=trace.is_error_turn,
                                                                      guardrail_result=guardrail_result,
                                                                      finish_reason=plan.finish_reason)
        trace.guardrail = guardrail_result

        if guardrail_result.action == "CLOSE":
            if self._links_in_background:
                self._mark_unlinked_experiences_pending(state)
            else:
                # Last chance for every experience that is still unlinked: one the planner did not name
                # because Stage 6 or the circuit breaker is what closed the turn, and one whose linking
                # failed earlier in this very turn.
                llm_calls += await self._link_unlinked_experiences(state)

        # Stage 7
        commit(state, directive=plan.directive, guardrail_result=guardrail_result, finish_reason=finish_reason)

        trace.llm_calls = llm_calls
        self._log_turn(state, trace)
        return guardrail_result.message, trace

    # ==========================================================================
    # Stages 2, 3 and 4
    # ==========================================================================

    async def _understand_and_plan(self, *,
                                   state: ConversationFlowState,
                                   turn: TurnContext,
                                   trace: TurnTrace) -> tuple[PlanResult, list[LLMStats]]:
        """
        Read the answer, record it and choose the next move.

        Turn 0 has no answer to read, so Stages 2 and 3 are skipped and the opener is planned straight away.
        """
        if turn.is_opener:
            return PlanResult(directive=self._planner.plan_opener(state)), []

        extraction, stats = await self._extractor.extract(state=state,
                                                          transcript=turn.transcript,
                                                          user_message=turn.user_message)
        trace.extraction = extraction
        trace.is_error_turn = extraction.is_error_turn

        trace.record = record(state, extraction, self._bundle)
        plan = self._planner.plan_turn(state_before=turn.state_before,
                                       state_after=state,
                                       extraction=extraction,
                                       user_message=turn.user_message)
        return plan, stats

    def _mark_unlinked_experiences_pending(self, state: ConversationFlowState) -> None:
        """Mark every unlinked experience as ``PENDING`` on a non-blocking closing turn."""
        if self._flow.milestones.link_skills.trigger == "never":
            return
        for experience in state.experiences:
            if experience.skill_linking_status == "NOT_READY":
                experience.skill_linking_status = "PENDING"

    async def _link_unlinked_experiences(self, state: ConversationFlowState) -> list[LLMStats]:
        """Link every experience that has no skills yet, on the turn that ends the interview."""
        if self._flow.milestones.link_skills.trigger == "never":
            return []
        unlinked = [experience.experience_id for experience in state.experiences if not experience.skills_linked]
        return await link_experiences(state, unlinked,
                                      skill_linker=self._skill_linker,
                                      country_of_user=self._country_of_user)

    # ==========================================================================
    # Stages 5 and 6
    # ==========================================================================

    async def _compose_and_verify(self, *,
                                  state: ConversationFlowState,
                                  directive: NextDirective,
                                  transcript: Transcript) -> tuple[GuardrailResult, list[LLMStats], bool]:
        """
        Phrase the move and check it, retrying once when the flow asks for it.

        ``on_violation: retry_once_then_fallback`` composes a second time with the violation spelled out;
        ``repair`` goes to the deterministic fallback at once. A fixed move carries its wording from the
        YAML, so there is nothing a retry could phrase differently and it goes straight to the fallback.
        Neither is there a retry when the Interviewer's call failed outright: the structured call has
        already used up its own attempts, and another call during an outage would only add latency.

        :return: What to send, the stats of the calls, and whether the Interviewer's LLM failed outright.
        """
        stats: list[LLMStats] = []
        result, failed, call_stats = await self._compose_once(state=state, directive=directive,
                                                              transcript=transcript, retry_feedback=None)
        stats += call_stats
        if not result.violations:
            return result, stats, failed

        may_retry = (self._flow.effective_guardrails.on_violation == "retry_once_then_fallback"
                     and directive.ask_mode != "fixed"
                     and not failed)
        if may_retry:
            self._logger.info("Stage 6 rejected a %s draft (%s). Composing once more.",
                              directive.action, result.violations)
            retried, failed, call_stats = await self._compose_once(
                state=state, directive=directive, transcript=transcript,
                retry_feedback=_retry_feedback(result.violations))
            stats += call_stats
            if not retried.violations:
                return retried, stats, failed
            result = retried

        self._logger.warning("Falling back to a deterministic message for a %s move after %s.",
                             directive.action, result.violations)
        fallback = GuardrailResult(message=guardrails.fallback_message(directive=directive,
                                                                       state=state,
                                                                       flow=self._flow),
                                   action=directive.action,
                                   violations=result.violations,
                                   used_fallback=True)
        return fallback, stats, failed

    async def _compose_once(self, *,
                            state: ConversationFlowState,
                            directive: NextDirective,
                            transcript: Transcript,
                            retry_feedback: str | None) -> tuple[GuardrailResult, bool, list[LLMStats]]:
        """One Stage 5 draft and the Stage 6 verdict on it."""
        output, stats = await self._interviewer.compose(state=state,
                                                        directive=directive,
                                                        transcript=transcript,
                                                        retry_feedback=retry_feedback)
        # An empty draft is not a failure: Stage 6 rejects it and a retry may fix it. Only a call that
        # never got an answer is, and that is what the circuit breaker counts.
        failed = output is None
        message = output.message if output is not None else ""
        result = guardrails.verify(message, directive=directive, state=state, flow=self._flow)
        if self._semantic_guardrails is not None and _needs_semantic_check(directive, result, self._flow):
            violations, check_stats = await self._semantic_guardrails.check(state=state,
                                                                            directive=directive,
                                                                            transcript=transcript,
                                                                            draft=result.message)
            stats = [*stats, *check_stats]
            result = result.model_copy(update={"violations": violations})
        return result, failed, stats

    # ==========================================================================
    # Circuit breaker (spec section 6.4)
    # ==========================================================================

    def _apply_circuit_breaker(self, *,
                               state: ConversationFlowState,
                               is_error_turn: bool,
                               guardrail_result: GuardrailResult,
                               finish_reason: FinishReason | None
                               ) -> tuple[GuardrailResult, FinishReason | None]:
        """
        Count the turns whose LLM calls failed and close the interview once there have been too many.

        One failed turn is survivable: the stage it hit has a deterministic fallback and the person still
        gets a sensible message. Several in a row mean the provider is down, and carrying on would only
        spend the question budget on fallbacks.
        """
        if is_error_turn:
            state.turn_tracking.consecutive_llm_failures += 1
        else:
            state.turn_tracking.consecutive_llm_failures = 0

        if state.turn_tracking.consecutive_llm_failures < MAX_CONSECUTIVE_LLM_FAILURES:
            return guardrail_result, finish_reason

        self._logger.error("Closing session %s after %d turns in a row whose LLM calls failed.",
                           state.session_id, state.turn_tracking.consecutive_llm_failures)
        closed = GuardrailResult(message=self._flow.closing.text,
                                 action="CLOSE",
                                 violations=guardrail_result.violations,
                                 used_fallback=True)
        return closed, ERROR_FINISH_REASON

    # ==========================================================================
    # Trace
    # ==========================================================================

    def _log_turn(self, state: ConversationFlowState, trace: TurnTrace) -> None:
        """Log one structured line per turn, so a conversation can be followed and replayed from the logs."""
        directive = trace.directive
        self._logger.info(
            "Conversation flow turn: flow=%s action=%s reason=%s questions=%d/%d experiences=%d finished=%s",
            self._flow.id,
            directive.action if directive else None,
            directive.reason if directive else None,
            state.turn_tracking.questions_used,
            state.turn_tracking.max_questions,
            len(state.experiences),
            state.finished,
            extra={
                "session_id": state.session_id,
                # The app's SessionIdLogFilter overwrites session_id with the request's context variable,
                # so the session the trace belongs to is also logged under a key that nothing rewrites.
                "trace_session_id": state.session_id,
                "flow_id": self._flow.id,
                "flow_version": self._flow.version,
                "turn_trace": trace.model_dump(mode="json"),
            },
        )


def _retry_feedback(violations: list[str]) -> str:
    """What to tell the Interviewer about the draft Stage 6 rejected."""
    return " ".join(RETRY_FEEDBACK.get(violation, f"Your previous answer was rejected: {violation}.")
                    for violation in violations)


def _needs_semantic_check(directive: NextDirective, result: GuardrailResult, flow: FlowConfig) -> bool:
    """
    Whether a draft the deterministic checks let through also goes to the semantic ones.

    A fixed move carries its wording from the YAML, so there is nothing to check. Neither is there when ``verify``
    already rejected the draft, or replaced it with the closing text because the question budget ran out. That
    replacement keeps the action of a closing move, so it is told apart by its text.
    """
    return (directive.ask_mode != "fixed"
            and not result.violations
            and result.action == directive.action
            and result.message != flow.closing.text)
