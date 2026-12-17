"""
One structured LLM call for a harness stage: send a system prompt and a user message, get a validated
Pydantic model back, and never raise.

Provider parity (spec section 6.4) is handled underneath by ``common_libs.llm``: the response schema is
passed per call, so Gemini asks for ``application/json`` with a ``response_schema`` and Anthropic forces
a single structured-output tool. Both come back as JSON text, which is validated here with Pydantic.

This is a deliberately smaller cousin of :class:`~app.agent.llm_caller.LLMCaller`: the harness needs a
tight, bounded retry (:data:`MAX_PARSE_ATTEMPTS`) and a ``None`` on failure rather than three attempts
and a best-effort response, because Stages 2 and 5 both have a deterministic fallback for a failed call.

Only a bad parse is retried here. A provider error is not: ``generate_content`` already retries those
with exponential backoff, and retrying again on top of that would double the wait during an outage.
"""
import logging
import time
from typing import Callable, TypeVar

from pydantic import BaseModel, ValidationError

from app.agent.agent_types import LLMStats
from common_libs.llm.models_utils import LLM, LLMConfig
from common_libs.observability.tracing import traced_observation, update_observation
from common_libs.text_formatters.extract_json import extract_json, ExtractJSONError

MAX_PARSE_ATTEMPTS = 2
"""
How many times one call is attempted when its answer does not parse, before it gives up and returns
``None`` (spec section 6.4). A provider error ends the call after the attempt it happened on.
"""

T = TypeVar("T", bound=BaseModel)

LLMFactory = Callable[..., LLM]
"""
Builds the LLM for a call, with the signature of :func:`common_libs.llm.factory.get_llm`:
``(*, system_instructions, config) -> LLM``. Tests pass a stub so no call leaves the process.
"""


async def call_structured(*,  # pylint: disable=too-many-arguments  # keyword-only: one per input of a call
                          llm_factory: LLMFactory,
                          llm_config: LLMConfig,
                          system_prompt: str,
                          user_message: str,
                          output_model: type[T],
                          logger: logging.Logger) -> tuple[T | None, list[LLMStats]]:
    """
    Call the LLM once (retrying only on a bad parse) and validate its answer against ``output_model``.

    The system prompt is session-static and is handed to the LLM as its system instructions, so the
    provider can serve it from its prefix cache across the turns of a session (spec section 6.1).

    This never raises: a provider error, an empty answer or an answer that does not fit the schema all
    end as ``None``, and the caller falls back. The stats of every attempt are returned either way, so a
    failed turn still shows its token cost.

    :param llm_factory: Builds the LLM, see :data:`LLMFactory`.
    :param llm_config: The model, temperature and tier for this call, see
        :func:`~app.conversation_flows.llm.model_resolution.resolve_llm_config`.
    :param system_prompt: The session-static instructions.
    :param user_message: The per-turn input (transcript first, dynamic block last).
    :param output_model: The Pydantic model the answer must follow.
    :param logger: Where attempts and failures are logged.
    :return: The parsed answer, or ``None`` when every attempt failed, and the stats of each attempt.
    """
    stats_list: list[LLMStats] = []

    with traced_observation(
            name=f"conversation_flows.call_structured.{output_model.__name__}",
            as_type="chain",
            input=user_message,
            metadata={"expected_response_type": output_model.__name__},
    ) as observation:
        llm = llm_factory(system_instructions=system_prompt, config=llm_config)

        for attempt in range(1, MAX_PARSE_ATTEMPTS + 1):
            parsed, stats, provider_failed = await _attempt(llm=llm, user_message=user_message,
                                                            output_model=output_model, attempt=attempt,
                                                            logger=logger)
            stats_list.append(stats)
            if parsed is not None:
                update_observation(observation, output=parsed, metadata={"attempts": attempt})
                return parsed, stats_list
            if provider_failed:
                # generate_content has already retried the provider with backoff; another attempt here
                # would only double the wait during an outage.
                break

        logger.error("Giving up on a %s after %d attempt(s). The stage falls back.",
                     output_model.__name__, len(stats_list))
        update_observation(observation, level="ERROR", status_message=stats_list[-1].error,
                           metadata={"attempts": len(stats_list)})
        return None, stats_list


async def _attempt(*,
                   llm: LLM,
                   user_message: str,
                   output_model: type[T],
                   attempt: int,
                   logger: logging.Logger) -> tuple[T | None, LLMStats, bool]:
    """
    One call and one parse.

    :return: The answer, or ``None`` with the failure recorded in the stats, and whether the failure
        was the provider's (which is not worth another attempt) rather than a bad parse.
    """
    started_at = time.time()
    try:
        response = await llm.generate_content(llm_input=user_message, response_schema=output_model)
    except Exception as e:  # pylint: disable=broad-exception-caught  # a provider error must not fail the turn
        logger.warning("Attempt %d to generate a %s failed: %s", attempt, output_model.__name__, e, exc_info=True)
        return None, LLMStats(error=f"attempt {attempt} failed to call the LLM: {e}",
                              prompt_token_count=0,
                              response_token_count=0,
                              response_time_in_sec=round(time.time() - started_at, 2)), True

    stats = LLMStats(prompt_token_count=response.prompt_token_count,
                     response_token_count=response.response_token_count,
                     response_time_in_sec=round(time.time() - started_at, 2))
    try:
        return _parse(response.text, output_model), stats, False
    except (ValidationError, ExtractJSONError, ValueError) as e:
        logger.warning("Attempt %d to parse a %s failed: %s", attempt, output_model.__name__, e)
        logger.debug("The answer that did not parse (first 500 chars): %s", (response.text or "")[:500])
        stats.error = f"attempt {attempt} failed to parse the answer: {e}"
        return None, stats, False


def _parse(response_text: str, output_model: type[T]) -> T:
    """
    Validate the answer against ``output_model``.

    Structured output makes the answer a JSON object that already follows the schema, so it is validated
    directly. A model that wraps it (for example in a markdown fence) falls back to extracting the object.
    """
    try:
        return output_model.model_validate_json(response_text)
    except ValidationError:
        return extract_json(response_text, output_model)
