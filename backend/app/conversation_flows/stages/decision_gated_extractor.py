"""
Stage 2: :class:`DecisionGatedExtractor`, the Extractor the harness runs.

It wraps the generative Extractor and puts a decision model (see :mod:`common_libs.llm.decision_models`) on
either side of it:

1. **The gate.** Before the generative call, one batched decision call asks how the answer relates to the
   question and whether it holds anything to record. When the decision model is confident that it does not
   (the person asked to stop, asked what the question means, said nothing usable, ruled out the topic, or has
   nothing more to add), the result is built here and the generative call is skipped. Anything less than
   confident goes to the generative Extractor, because a skipped call that should have run loses what the
   person said.
2. **The type check.** After the generative call, one batched decision call asks the type of each experience
   it added. A type the decision model is not confident in is left ``UNKNOWN``, so the planner asks about it
   (``CLARIFY_TYPE``) instead of the session keeping a guess. It runs only when the flow clarifies unknown
   types, since otherwise nothing would ask about it. A type set by an update is not checked: it is the
   person's answer to that question, or their correction. A type is also kept when leaving it ``UNKNOWN``
   would merge the experience into a different one, recorded earlier or added by the same answer, because
   ``UNKNOWN`` merges with any type.

A failed decision call never fails the turn: the gate falls through to the generative Extractor, and the type
check keeps the generative types.
"""
import logging
from collections.abc import Sequence
from typing import get_args

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE
from app.conversation_flows.llm.decision_call import DecisionLLMFactory, call_decisions
from app.conversation_flows.protocols import Extractor, Transcript
from app.conversation_flows.stages.prompts import extractor_decision_input
from app.conversation_flows.state import (
    AddExperienceCall,
    ExtractionDecisions,
    ExtractionIntent,
    ExtractionResult,
    ConversationFlowState,
    MarkTopicCoveredCall,
    ToolCall,
)
from app.conversation_flows.tools.executor import execute_tool_calls
from common_libs.llm.decision_models import (
    NO,
    DecisionAnswer,
    DecisionLLMConfig,
    DecisionQuestion,
    DecisionResponse,
)
from common_libs.llm.factory import get_decision_llm

INFORMATIVE_INTENTS: frozenset[ExtractionIntent] = frozenset({"PROVIDED_TARGET_INFO", "PROVIDED_OTHER_TOPIC_INFO"})
"""The intents of an answer that gives information about work, which only the generative Extractor can record."""

NO_OP_INTENTS: frozenset[ExtractionIntent] = frozenset(get_args(ExtractionIntent)) - INFORMATIVE_INTENTS
"""The intents of an answer that records no work, and so can be settled without the generative Extractor."""

GATE_THRESHOLD = 0.9
"""
How confident the decision model must be that an answer records nothing before the generative call is skipped.
High, because a wrongly skipped call loses what the person said, while a needless one only costs time.
"""

TYPE_THRESHOLD = 0.7
"""How confident the decision model must be in an experience type before it is kept rather than left ``UNKNOWN``."""

DECISION_TIMEOUT_SECONDS = 2.0
"""How long one decision call may take before the Extractor carries on without it."""

_TOPIC_TARGETS = frozenset({"topic", "topic_follow_up"})

_TYPE_QUESTION_PREFIX = "type_"


class DecisionGatedExtractor:
    """
    An :class:`~app.conversation_flows.protocols.Extractor` that runs a decision model around a generative one.

    Like :class:`~app.conversation_flows.stages.extractor.LLMExtractor`, it holds no per-session state.
    """

    def __init__(self,
                 bundle: FlowBundle,
                 *,
                 inner: Extractor,
                 decision_llm_factory: DecisionLLMFactory = get_decision_llm,
                 logger: logging.Logger | None = None) -> None:
        """
        :param bundle: The pinned specs.
        :param inner: The generative Extractor that reads the answers the gate lets through.
        :param decision_llm_factory: Builds the decision model. Tests pass a stub so no call leaves the process.
        :param logger: Where failures are logged.
        """
        self._bundle = bundle
        self._inner = inner
        self._decision_llm_factory = decision_llm_factory
        self._logger = logger or logging.getLogger(__name__)
        self._preamble = extractor_decision_input.build_preamble(bundle)
        clarify = bundle.flow.config.strategy.clarify_unknown_type
        # An UNKNOWN type is only worth leaving when the planner asks about it, and when there is a choice to make.
        self._checks_types = (clarify is not None and clarify.enabled
                              and len(bundle.experience_types.config.type_ids) >= 2)

    async def extract(self,
                      *,
                      state: ConversationFlowState,
                      transcript: Transcript,
                      user_message: str) -> tuple[ExtractionResult, list[LLMStats]]:
        """
        Read ``user_message`` and return what it says as tool calls, skipping the generative call when it can.

        :param state: The state before this turn.
        :param transcript: The conversation so far, including the pair this ``user_message`` closes.
        :param user_message: The answer to extract from.
        :return: What was read, and the stats of every call, decision calls included.
        """
        context = extractor_decision_input.build_context(state=state, conversation=transcript, user_message=user_message)

        gate, stats = await self._decide(context=context, questions=extractor_decision_input.gate_questions(), name="gate")
        settled = self._settle_without_extraction(state, gate) if gate is not None else None
        if settled is not None:
            return settled, stats

        extraction, extraction_stats = await self._inner.extract(state=state,
                                                                 transcript=transcript,
                                                                 user_message=user_message)
        stats += extraction_stats
        if extraction.is_error_turn:
            return extraction, stats

        extraction, type_stats = await self._check_types(state=state, context=context, extraction=extraction)
        return extraction, stats + type_stats

    # ==========================================================================
    # The gate
    # ==========================================================================

    def _settle_without_extraction(self,
                                   state: ConversationFlowState,
                                   gate: DecisionResponse) -> ExtractionResult | None:
        """The result of an answer the gate is confident records nothing, or ``None`` to run the Extractor."""
        intent_answer = gate.answer_to(extractor_decision_input.INTENT_QUESTION_ID)
        records_work_answer = gate.answer_to(extractor_decision_input.RECORDS_WORK_QUESTION_ID)
        if intent_answer is None or records_work_answer is None:
            return None

        intent, intent_probability = intent_answer.top
        no_work_probability = records_work_answer.probability_of(NO)
        if (intent not in NO_OP_INTENTS
                or intent_probability < GATE_THRESHOLD or no_work_probability < GATE_THRESHOLD):
            return None

        tool_calls = self._topic_calls(state, intent)
        if tool_calls is None:
            return None

        return ExtractionResult(
            reasoning=(f"Settled by the decision model: {intent} (p={intent_probability:.2f}), "
                       f"nothing to record (p={no_work_probability:.2f})."),
            intent=intent,  # type: ignore[arg-type]  # one of NO_OP_INTENTS
            tool_calls=tool_calls,
            decisions=ExtractionDecisions(fast_path=True),
        )

    @staticmethod
    def _topic_calls(state: ConversationFlowState, intent: str) -> list[ToolCall] | None:
        """
        The topic the answer closes, as the generative Extractor would have marked it.

        The topic is the one the last question asked about. A topic ruled out when the last question was not
        about a topic cannot be placed here, so it returns ``None`` and the generative Extractor works it out.
        """
        target = state.turn_tracking.current_target
        topic_id = target.id if target is not None and target.kind in _TOPIC_TARGETS else None

        if intent == "RULED_OUT_TOPIC":
            if topic_id is None:
                return None
            return [MarkTopicCoveredCall(topic=topic_id, reason="none_reported")]
        if intent == "NO_MORE_INFO" and topic_id is not None:
            return [MarkTopicCoveredCall(topic=topic_id, reason="user_confirmed_complete")]
        return []

    # ==========================================================================
    # The type check
    # ==========================================================================

    async def _check_types(self, *,
                           state: ConversationFlowState,
                           context: str,
                           extraction: ExtractionResult) -> tuple[ExtractionResult, list[LLMStats]]:
        """``extraction`` with each new experience whose type the decision model doubts left ``UNKNOWN``."""
        typed_calls = {f"{_TYPE_QUESTION_PREFIX}{index}": (index, call)
                       for index, call in enumerate(extraction.tool_calls)
                       if _needs_type_check(call)}
        not_checked = extraction.model_copy(update={"decisions": ExtractionDecisions(fast_path=False)})
        if not typed_calls or not self._checks_types:
            return not_checked, []

        questions = [extractor_decision_input.type_question(question_id=question_id, title=call.title, bundle=self._bundle)
                     for question_id, (_, call) in typed_calls.items()]
        response, stats = await self._decide(context=context, questions=questions, name="experience_types")
        if response is None:
            return not_checked, stats

        doubted = [(index, call) for question_id, (index, call) in typed_calls.items()
                   if not _confident_in_type(response.answer_to(question_id), call)]
        return self._leave_types_unknown(state, extraction, doubted), stats

    def _leave_types_unknown(self,
                             state: ConversationFlowState,
                             extraction: ExtractionResult,
                             doubted: list[tuple[int, AddExperienceCall]]) -> ExtractionResult:
        """
        ``extraction`` with each of the ``doubted`` calls, by index, left ``UNKNOWN``, unless that would merge
        its experience into another one.
        """
        tool_calls: list[ToolCall] = list(extraction.tool_calls)
        types_left_unknown: list[str] = []
        recorded_as_extracted = self._experiences_recorded(state, tool_calls) if doubted else []
        for index, call in doubted:
            with_unknown = [*tool_calls[:index],
                            call.model_copy(update={"experience_type": UNKNOWN_EXPERIENCE_TYPE}),
                            *tool_calls[index + 1:]]
            if self._experiences_recorded(state, with_unknown) != recorded_as_extracted:
                continue
            types_left_unknown.append(call.title)
            tool_calls = with_unknown

        return extraction.model_copy(update={
            "tool_calls": tool_calls,
            "decisions": ExtractionDecisions(fast_path=False, types_left_unknown=types_left_unknown),
        })

    def _experiences_recorded(self, state: ConversationFlowState, tool_calls: Sequence[ToolCall]) -> list[str | None]:
        """
        The experience each of ``tool_calls`` would land on, found by recording them on a copy of ``state``.

        ``UNKNOWN`` merges with any type, so leaving a type ``UNKNOWN`` can fold the experience into another one,
        recorded on an earlier turn or added by this same answer, that its own type keeps it apart from. Comparing
        where every call lands, with and without the change, catches both.
        """
        result = execute_tool_calls(state.model_copy(deep=True), list(tool_calls),
                                    types=self._bundle.experience_types.config,
                                    flow=self._bundle.flow.config)
        return [tool_result.experience_id for tool_result in result.tool_results]

    async def _decide(self, *,
                      context: str,
                      questions: Sequence[DecisionQuestion],
                      name: str) -> tuple[DecisionResponse | None, list[LLMStats]]:
        return await call_decisions(decision_llm_factory=self._decision_llm_factory,
                                    llm_config=DecisionLLMConfig(),
                                    preamble=self._preamble,
                                    context=context,
                                    questions=questions,
                                    timeout_seconds=DECISION_TIMEOUT_SECONDS,
                                    name=f"extractor.{name}",
                                    logger=self._logger)


def _needs_type_check(call: ToolCall) -> bool:
    """
    Whether ``call`` adds an experience with a type, other than ``UNKNOWN``, that the decision model checks.

    Only new experiences are checked. A type set by an update comes from the person answering the type question
    or correcting a type, so it is what they said, and the decision model must not override it.
    """
    return isinstance(call, AddExperienceCall) and call.experience_type != UNKNOWN_EXPERIENCE_TYPE


def _confident_in_type(answer: DecisionAnswer | None, call: AddExperienceCall) -> bool:
    """Whether the decision model gives the type of ``call`` enough probability to keep it."""
    return answer is not None and answer.probability_of(call.experience_type) >= TYPE_THRESHOLD
