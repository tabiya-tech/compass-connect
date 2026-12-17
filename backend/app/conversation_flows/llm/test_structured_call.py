# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the one structured call both LLM stages are built on."""
import logging

import pytest
from pydantic import BaseModel

from app.conversation_flows._test_doubles import FAKE_PROMPT_TOKENS, FAKE_RESPONSE_TOKENS, FakeLLMFactory
from app.conversation_flows.llm.structured_call import MAX_PARSE_ATTEMPTS, call_structured
from common_libs.llm.models_utils import LLMConfig

logger = logging.getLogger(__name__)


class _Answer(BaseModel):
    """The shape the tests ask the fake LLM for."""
    message: str


async def _call(factory: FakeLLMFactory, *, system_prompt: str = "the system prompt"):
    return await call_structured(llm_factory=factory,
                                 llm_config=LLMConfig(),
                                 system_prompt=system_prompt,
                                 user_message="the user message",
                                 output_model=_Answer,
                                 logger=logger)


class TestCallStructured:
    """Tests for `call_structured`."""

    @pytest.mark.asyncio
    async def test_returns_the_answer_when_the_model_answers_with_the_schema(self):
        # GIVEN an LLM that answers with a valid object
        given_factory = FakeLLMFactory(_Answer(message="hello"))

        # WHEN the call is made
        actual_answer, actual_stats = await _call(given_factory)

        # THEN expect the parsed answer
        assert actual_answer == _Answer(message="hello")
        # AND expect the tokens of the one attempt it took to be reported
        assert len(actual_stats) == 1
        assert actual_stats[0].error == ""
        assert actual_stats[0].prompt_token_count == FAKE_PROMPT_TOKENS
        assert actual_stats[0].response_token_count == FAKE_RESPONSE_TOKENS

    @pytest.mark.asyncio
    async def test_hands_the_system_prompt_and_the_schema_to_the_model(self):
        # GIVEN an LLM that answers with a valid object
        given_factory = FakeLLMFactory(_Answer(message="hello"))

        # WHEN the call is made with a system prompt
        await _call(given_factory, system_prompt="the session-static instructions")

        # THEN expect the system prompt to be the model's system instructions, so a provider can cache it
        assert given_factory.system_instructions == ["the session-static instructions"]
        # AND expect the answer to have been asked for as structured output
        assert given_factory.response_schemas == [_Answer]
        # AND expect the user message to be what was sent
        assert given_factory.user_messages == ["the user message"]

    @pytest.mark.asyncio
    async def test_retries_once_and_returns_the_answer_when_the_first_answer_does_not_parse(self):
        # GIVEN an LLM that answers with something unparseable, then with a valid object
        given_factory = FakeLLMFactory("not json at all", _Answer(message="hello"))

        # WHEN the call is made
        actual_answer, actual_stats = await _call(given_factory)

        # THEN expect the answer of the second attempt
        assert actual_answer == _Answer(message="hello")
        # AND expect both attempts to be reported, the first one as a failure
        assert len(actual_stats) == 2
        assert actual_stats[0].error != ""
        assert actual_stats[1].error == ""

    @pytest.mark.asyncio
    async def test_returns_nothing_when_every_attempt_fails_to_parse(self):
        # GIVEN an LLM that never answers with something that parses
        given_factory = FakeLLMFactory("not json at all")

        # WHEN the call is made
        actual_answer, actual_stats = await _call(given_factory)

        # THEN expect no answer, so the stage can fall back
        assert actual_answer is None
        # AND expect every attempt to have been made and reported as a failure
        assert given_factory.call_count == MAX_PARSE_ATTEMPTS
        assert len(actual_stats) == MAX_PARSE_ATTEMPTS
        assert all(stats.error for stats in actual_stats)

    @pytest.mark.asyncio
    async def test_returns_nothing_when_the_answer_does_not_fit_the_schema(self):
        # GIVEN an LLM that answers with JSON that is missing a required field
        given_factory = FakeLLMFactory('{"not_the_message": "hello"}')

        # WHEN the call is made
        actual_answer, _ = await _call(given_factory)

        # THEN expect no answer
        assert actual_answer is None

    @pytest.mark.asyncio
    async def test_does_not_raise_when_the_provider_fails(self):
        # GIVEN an LLM whose provider is down
        given_factory = FakeLLMFactory(RuntimeError("the provider is unavailable"))

        # WHEN the call is made
        actual_answer, actual_stats = await _call(given_factory)

        # THEN expect no answer and no exception, so the turn survives the outage
        assert actual_answer is None
        # AND expect the failure to be reported
        assert len(actual_stats) == 1
        assert "the provider is unavailable" in actual_stats[0].error

    @pytest.mark.asyncio
    async def test_does_not_retry_when_the_provider_fails(self):
        # GIVEN an LLM whose provider fails once, then would answer with a valid object
        given_factory = FakeLLMFactory(RuntimeError("the provider is unavailable"), _Answer(message="hello"))

        # WHEN the call is made
        actual_answer, _ = await _call(given_factory)

        # THEN expect it to give up after the one attempt, because the provider call already retried with backoff
        assert given_factory.call_count == 1
        assert actual_answer is None

    @pytest.mark.asyncio
    async def test_recovers_an_answer_the_model_wrapped_in_a_markdown_fence(self):
        # GIVEN an LLM that wraps its JSON in a markdown fence, as some models do
        given_factory = FakeLLMFactory('```json\n{"message": "hello"}\n```')

        # WHEN the call is made
        actual_answer, actual_stats = await _call(given_factory)

        # THEN expect the answer to be recovered on the first attempt
        assert actual_answer == _Answer(message="hello")
        assert len(actual_stats) == 1
