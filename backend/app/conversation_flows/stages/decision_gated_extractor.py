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
   it typed. A type the decision model is not confident in is left ``UNKNOWN``, so the planner asks about it
   (``CLARIFY_TYPE``) instead of the session keeping a guess.

A failed decision call never fails the turn: the gate falls through to the generative Extractor, and the type
check keeps the generative types.
"""
import logging
from typing import get_args

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE
from app.conversation_flows.llm.decision_call import DecisionLLMFactory, call_decisions
from app.conversation_flows.protocols import Extractor, Transcript
from app.conversation_flows.stages.prompts import decision_prompt
from app.conversation_flows.state import (
    AddExperienceCall,
    ExtractionDecisions,
    ExtractionIntent,
    ExtractionResult,
    HarnessSessionState,
    MarkTopicCoveredCall,
    ToolCall,
    UpdateExperienceCall,
)
from common_libs.llm.decision_models import NO, ChoiceQuestion, DecisionLLMConfig, DecisionResponse, YesNoQuestion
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
        self._system_prompt = decision_prompt.build_system_prompt(bundle)

    async def extract(self,
                      *,
                      state: HarnessSessionState,
                      transcript: Transcript,
                      user_message: str) -> tuple[ExtractionResult, list[LLMStats]]:
        """
        Read ``user_message`` and return what it says as tool calls, skipping the generative call when it can.

        :param state: The state before this turn.
        :param transcript: The conversation so far, including the pair this ``user_message`` closes.
        :param user_message: The answer to extract from.
        :return: What was read, and the stats of every call, decision calls included.
        """
        context = decision_prompt.build_context(state=state, conversation=transcript, user_message=user_message)

        gate, stats = await self._decide(context=context, questions=decision_prompt.gate_questions(), name="gate")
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
                                   state: HarnessSessionState,
                                   gate: DecisionResponse) -> ExtractionResult | None:
        """The result of an answer the gate is confident records nothing, or ``None`` to run the Extractor."""
        intent_answer = gate.answer_to(decision_prompt.INTENT_QUESTION_ID)
        records_work_answer = gate.answer_to(decision_prompt.RECORDS_WORK_QUESTION_ID)
        if intent_answer is None or records_work_answer is None:
            return None

        intent, intent_probability = intent_answer.top
        no_work_probability = records_work_answer.probability_of(NO)
        threshold = GATE_THRESHOLD
        if intent not in NO_OP_INTENTS or intent_probability < threshold or no_work_probability < threshold:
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
    def _topic_calls(state: HarnessSessionState, intent: str) -> list[ToolCall] | None:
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
                           state: HarnessSessionState,
                           context: str,
                           extraction: ExtractionResult) -> tuple[ExtractionResult, list[LLMStats]]:
        """``extraction`` with every type the decision model is not confident in left ``UNKNOWN``."""
        typed_calls = {f"{_TYPE_QUESTION_PREFIX}{index}": (index, call)
                       for index, call in enumerate(extraction.tool_calls)
                       if _typed(call)}
        not_checked = extraction.model_copy(update={"decisions": ExtractionDecisions(fast_path=False)})
        if not typed_calls or len(self._bundle.experience_types.config.type_ids) < 2:
            # Nothing was typed, or there is only one type to choose from, so there is nothing to check.
            return not_checked, []

        questions = [decision_prompt.type_question(question_id=question_id,
                                                   title=_title_of(state, call),
                                                   bundle=self._bundle)
                     for question_id, (_, call) in typed_calls.items()]
        response, stats = await self._decide(context=context, questions=questions, name="experience_types")
        if response is None:
            return not_checked, stats

        tool_calls: list[ToolCall | None] = list(extraction.tool_calls)
        types_left_unknown: list[str] = []
        for question_id, (index, call) in typed_calls.items():
            answer = response.answer_to(question_id)
            if answer is not None and answer.probability_of(call.experience_type) >= TYPE_THRESHOLD:
                continue
            types_left_unknown.append(_title_of(state, call))
            tool_calls[index] = _without_type(call)

        return extraction.model_copy(update={
            "tool_calls": [call for call in tool_calls if call is not None],
            "decisions": ExtractionDecisions(fast_path=False, types_left_unknown=types_left_unknown),
        }), stats

    async def _decide(self, *,
                      context: str,
                      questions: list[ChoiceQuestion] | tuple[ChoiceQuestion | YesNoQuestion, ...],
                      name: str) -> tuple[DecisionResponse | None, list[LLMStats]]:
        return await call_decisions(decision_llm_factory=self._decision_llm_factory,
                                    llm_config=DecisionLLMConfig(),
                                    system_prompt=self._system_prompt,
                                    context=context,
                                    questions=questions,
                                    timeout_seconds=DECISION_TIMEOUT_SECONDS,
                                    name=f"extractor.{name}",
                                    logger=self._logger)


def _typed(call: ToolCall) -> bool:
    """Whether ``call`` sets a type, other than ``UNKNOWN``, that the decision model can check."""
    if isinstance(call, (AddExperienceCall, UpdateExperienceCall)):
        return call.experience_type is not None and call.experience_type != UNKNOWN_EXPERIENCE_TYPE
    return False


def _title_of(state: HarnessSessionState, call: AddExperienceCall | UpdateExperienceCall) -> str:
    """How the experience ``call`` types is called: its new title, else its recorded one, else its ID."""
    if call.title or isinstance(call, AddExperienceCall):
        return call.title or ""
    experience = state.find_experience(call.experience_id)
    return experience.title if experience is not None else call.experience_id


def _without_type(call: AddExperienceCall | UpdateExperienceCall) -> ToolCall | None:
    """
    ``call`` without the type the decision model was not confident in.

    A new experience is added as ``UNKNOWN``. An update only drops its type change, so a type the session
    already holds is not overwritten with ``UNKNOWN``, and an update that changed nothing else is dropped.
    """
    if isinstance(call, AddExperienceCall):
        return call.model_copy(update={"experience_type": UNKNOWN_EXPERIENCE_TYPE})
    if call.title is None and call.merge_into_id is None:
        return None
    return call.model_copy(update={"experience_type": None})
