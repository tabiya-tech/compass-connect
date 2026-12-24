"""
Stage 6, second pass: :class:`DecisionGuardrails`, the checks that need to understand the Interviewer's draft.

:func:`~app.conversation_flows.stages.guardrails.verify` catches what a string comparison can: an empty draft,
too many question marks, a near-verbatim repeat. This pass catches what it cannot, in one batched decision call
(see :mod:`common_libs.llm.decision_models`):

- a question asked again in other words;
- a word or sentence in another language;
- several asks behind one question mark, when the flow allows one question per message;
- a draft that does not do what its move is for: a closing that asks something, a topic question that drops part
  of its canonical wording, a type question that asks about more than the type, a depth question about the wrong
  experience or about what is already recorded.

A rule is broken only when the decision model is confident it is, because a wrongly rejected draft costs a retry
or a fallback message. A failed decision call never fails the turn: the draft keeps the verdict of ``verify``.
"""
import logging

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.llm.decision_call import DecisionLLMFactory, call_decisions
from app.conversation_flows.protocols import Transcript
from app.conversation_flows.stages.prompts import guardrails_decision_input, interviewer_prompt
from app.conversation_flows.state import ConversationFlowState, NextDirective
from common_libs.llm.decision_models import YES, DecisionLLMConfig
from common_libs.llm.factory import get_decision_llm

VIOLATION_THRESHOLD = 0.9
"""
How confident the decision model must be that a draft breaks a rule before it is rejected. High, because a
wrongly rejected draft costs another Interviewer call or a fallback message, while a missed one is still a
sensible message.
"""

DECISION_TIMEOUT_SECONDS = 2.0
"""How long the decision call may take before the draft is let through on the verdict of ``verify`` alone."""


class DecisionGuardrails:
    """
    A :class:`~app.conversation_flows.protocols.SemanticGuardrails` backed by a decision model.

    It holds no per-session state, so one instance can check the drafts of every session that pinned ``bundle``.
    """

    def __init__(self,
                 bundle: FlowBundle,
                 *,
                 decision_llm_factory: DecisionLLMFactory = get_decision_llm,
                 logger: logging.Logger | None = None) -> None:
        """
        :param bundle: The pinned specs.
        :param decision_llm_factory: Builds the decision model. Tests pass a stub so no call leaves the process.
        :param logger: Where failures are logged.
        """
        self._guardrails_config = bundle.flow.config.effective_guardrails
        self._language = interviewer_prompt.language_of(bundle.region_context.config)
        self._decision_llm_factory = decision_llm_factory
        self._logger = logger or logging.getLogger(__name__)
        self._preamble = guardrails_decision_input.build_preamble(bundle)

    async def check(self, *,
                    state: ConversationFlowState,
                    directive: NextDirective,
                    transcript: Transcript,
                    draft: str) -> tuple[list[str], list[LLMStats]]:
        """
        The rules ``draft`` breaks, in the order they were asked about, and the stats of the call.

        :param state: The current state.
        :param directive: The move the draft phrases.
        :param transcript: The conversation so far, oldest first.
        :param draft: The draft, as ``verify`` let it through.
        :return: The violations, empty when the call failed, and the stats of the call.
        """
        questions = guardrails_decision_input.questions(state=state,
                                                        directive=directive,
                                                        guardrails_config=self._guardrails_config,
                                                        language=self._language)
        response, stats = await call_decisions(
            decision_llm_factory=self._decision_llm_factory,
            llm_config=DecisionLLMConfig(),
            preamble=self._preamble,
            context=guardrails_decision_input.build_context(state=state, directive=directive,
                                                           transcript=transcript, draft=draft),
            questions=questions,
            timeout_seconds=DECISION_TIMEOUT_SECONDS,
            name=f"guardrails.{directive.action}",
            logger=self._logger,
        )
        if response is None:
            return [], stats

        violations = []
        for question in questions:
            answer = response.answer_to(question.id)
            if answer is not None and answer.probability_of(YES) >= VIOLATION_THRESHOLD:
                violations.append(question.id)
        return violations, stats
