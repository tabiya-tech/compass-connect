"""
One decision call for a harness stage: ask a batch of closed-set questions about a context, get a probability
per option back, and never raise.

This is the decision-model counterpart of :func:`~app.conversation_flows.llm.structured_call.call_structured`.
A decision call always sits next to a generative path that can do the same job more slowly, so on any failure
(a provider error, a timeout, an answer that does not cover every question) it returns ``None`` and the stage
carries on without it. It is not retried: a retry would cost more time than it is meant to save.
"""
import asyncio
import logging
import time
from collections.abc import Sequence
from typing import Callable

from app.agent.agent_types import LLMStats
from common_libs.llm.decision_models import (
    ChoiceQuestion,
    DecisionLLM,
    DecisionLLMConfig,
    DecisionResponse,
    YesNoQuestion,
)
from common_libs.observability.tracing import traced_observation, update_observation

DecisionLLMFactory = Callable[..., DecisionLLM]
"""
Builds the decision model for a call, with the signature of :func:`common_libs.llm.factory.get_decision_llm`:
``(*, system_instructions, config) -> DecisionLLM``. Tests pass a stub so no call leaves the process.
"""


async def call_decisions(*,  # pylint: disable=too-many-arguments  # keyword-only: one per input of a call
                         decision_llm_factory: DecisionLLMFactory,
                         llm_config: DecisionLLMConfig,
                         system_prompt: str,
                         context: str,
                         questions: Sequence[YesNoQuestion | ChoiceQuestion],
                         timeout_seconds: float,
                         name: str,
                         logger: logging.Logger) -> tuple[DecisionResponse | None, list[LLMStats]]:
    """
    Ask ``questions`` about ``context`` in one call.

    This never raises. The stats of the call are returned either way, marked as a decision call, so a turn
    shows what the decision model cost it even when its answer was not used.

    :param decision_llm_factory: Builds the decision model, see :data:`DecisionLLMFactory`.
    :param llm_config: Which decision model to call.
    :param system_prompt: The session-static instructions, handed to the model as its system instructions.
    :param context: What the questions are about.
    :param questions: The questions, each with a distinct ``id``.
    :param timeout_seconds: How long the call may take before it is abandoned.
    :param name: What the call is for, used to name its trace and its log lines.
    :param logger: Where failures are logged.
    :return: The answers, or ``None`` when the call failed or did not answer every question, and its stats.
    """
    with traced_observation(
            name=f"conversation_flows.call_decisions.{name}",
            as_type="chain",
            input=context,
            metadata={"questions": [question.model_dump() for question in questions]},
    ) as observation:
        started_at = time.time()
        try:
            decision_llm = decision_llm_factory(system_instructions=system_prompt, config=llm_config)
            response = await asyncio.wait_for(decision_llm.decide(context=context, questions=questions),
                                              timeout=timeout_seconds)
        except Exception as e:  # pylint: disable=broad-exception-caught  # the stage falls back to its generative path
            error = (f"the decision call timed out after {timeout_seconds}s" if isinstance(e, TimeoutError)
                     else f"the decision call failed: {e!r}")
            logger.warning("%s: %s. Carrying on without it.", name, error)
            update_observation(observation, level="WARNING", status_message=error)
            return None, [_stats(started_at, prompt_token_count=0, error=error)]

        stats = _stats(started_at, prompt_token_count=response.prompt_token_count)
        if not response.answers_all_of(questions):
            stats.error = "the decision call did not answer every question over its own options"
            logger.warning("%s: %s. Carrying on without it.", name, stats.error)
            update_observation(observation, level="WARNING", status_message=stats.error, output=response)
            return None, [stats]

        update_observation(observation, output=response)
        return response, [stats]


def _stats(started_at: float, *, prompt_token_count: int, error: str = "") -> LLMStats:
    """The stats of one decision call. A decision model generates no output tokens."""
    return LLMStats(error=error,
                    prompt_token_count=prompt_token_count,
                    response_token_count=0,
                    response_time_in_sec=round(time.time() - started_at, 2),
                    model_kind="decision")
