# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the one decision call the decision-gated stages are built on."""
import logging

import pytest

from app.conversation_flows._test_doubles import (
    FAKE_PROMPT_TOKENS,
    FakeDecisionLLMFactory,
    answer_favouring,
    answering,
)
from app.conversation_flows.llm.decision_call import call_decisions
from common_libs.llm.decision_models import (
    ChoiceQuestion,
    DecisionLLMConfig,
    DecisionResponse,
    YesNoQuestion,
)

logger = logging.getLogger(__name__)

A_YES_NO_QUESTION = YesNoQuestion(id="is_it", question="Is it?")
A_CHOICE_QUESTION = ChoiceQuestion(id="which", question="Which one?", options=("first", "second", "third"))
THE_QUESTIONS = (A_YES_NO_QUESTION, A_CHOICE_QUESTION)


async def _call(factory: FakeDecisionLLMFactory, *,
                llm_config: DecisionLLMConfig = DecisionLLMConfig(),
                system_prompt: str = "the system prompt",
                context: str = "the context",
                timeout_seconds: float = 1.0):
    return await call_decisions(decision_llm_factory=factory,
                                llm_config=llm_config,
                                system_prompt=system_prompt,
                                context=context,
                                questions=THE_QUESTIONS,
                                timeout_seconds=timeout_seconds,
                                name="test",
                                logger=logger)


class TestCallDecisions:
    """Tests for `call_decisions`."""

    @pytest.mark.asyncio
    async def test_returns_the_answers_when_every_question_is_answered(self):
        # GIVEN a decision model that answers every question over its own options
        given_factory = FakeDecisionLLMFactory(answering({"which": ("second", 0.8)}))

        # WHEN the call is made
        actual_response, actual_stats = await _call(given_factory)

        # THEN expect the answers
        assert actual_response is not None
        assert actual_response.answer_to("which").top == ("second", 0.8)
        # AND expect the stats of one decision call, which generates no output tokens
        assert len(actual_stats) == 1
        assert actual_stats[0].error == ""
        assert actual_stats[0].model_kind == "decision"
        assert actual_stats[0].prompt_token_count == FAKE_PROMPT_TOKENS
        assert actual_stats[0].response_token_count == 0

    @pytest.mark.asyncio
    async def test_hands_the_prompt_the_context_the_questions_and_the_config_to_the_model(self):
        # GIVEN a decision model that answers every question
        given_factory = FakeDecisionLLMFactory(answering({}))
        given_config = DecisionLLMConfig(language_model_name="given-decision-model")

        # WHEN the call is made
        await _call(given_factory, llm_config=given_config, system_prompt="given instructions",
                    context="given context")

        # THEN expect the model to be built with the system prompt and the config
        assert given_factory.system_instructions == ["given instructions"]
        assert given_factory.configs == [given_config]
        # AND expect it to be asked every question about the context, in one call
        assert given_factory.contexts == ["given context"]
        assert given_factory.questions == [list(THE_QUESTIONS)]

    @pytest.mark.asyncio
    async def test_returns_none_when_the_model_fails(self):
        # GIVEN a decision model that fails
        given_error = RuntimeError("the decision model is down")
        given_factory = FakeDecisionLLMFactory(given_error)

        # WHEN the call is made
        actual_response, actual_stats = await _call(given_factory)

        # THEN expect no answers, and no exception
        assert actual_response is None
        # AND expect the failure to be recorded in the stats of the call
        assert len(actual_stats) == 1
        assert str(given_error) in actual_stats[0].error
        assert actual_stats[0].model_kind == "decision"

    @pytest.mark.asyncio
    async def test_returns_none_when_the_model_cannot_be_built(self):
        # GIVEN a factory that cannot build a decision model, e.g. on a provider without one
        def given_factory(**_):
            raise ValueError("no decision model for this provider")

        # WHEN the call is made
        actual_response, actual_stats = await call_decisions(decision_llm_factory=given_factory,
                                                             llm_config=DecisionLLMConfig(),
                                                             system_prompt="the system prompt",
                                                             context="the context",
                                                             questions=THE_QUESTIONS,
                                                             timeout_seconds=1.0,
                                                             name="test",
                                                             logger=logger)

        # THEN expect no answers, and no exception
        assert actual_response is None
        assert "no decision model" in actual_stats[0].error

    @pytest.mark.asyncio
    async def test_returns_none_when_the_model_takes_longer_than_the_timeout(self):
        # GIVEN a decision model that answers only after the timeout
        given_timeout_seconds = 0.01
        given_factory = FakeDecisionLLMFactory(answering({}), delay_seconds=given_timeout_seconds * 20)

        # WHEN the call is made
        actual_response, actual_stats = await _call(given_factory, timeout_seconds=given_timeout_seconds)

        # THEN expect no answers, and the timeout recorded in the stats
        assert actual_response is None
        assert "timed out" in actual_stats[0].error

    @pytest.mark.asyncio
    async def test_returns_none_when_a_question_is_left_unanswered(self):
        # GIVEN a decision model that answers only the first question
        given_factory = FakeDecisionLLMFactory(DecisionResponse(
            answers=(answer_favouring(A_YES_NO_QUESTION, "yes", 0.9),),
            prompt_token_count=FAKE_PROMPT_TOKENS))

        # WHEN the call is made
        actual_response, actual_stats = await _call(given_factory)

        # THEN expect no answers, because a stage cannot act on half of them
        assert actual_response is None
        assert actual_stats[0].error != ""

    @pytest.mark.asyncio
    async def test_returns_none_when_an_answer_is_over_other_options(self):
        # GIVEN a decision model that answers the choice question with an option it was not offered
        given_factory = FakeDecisionLLMFactory(DecisionResponse(
            answers=(answer_favouring(A_YES_NO_QUESTION, "yes", 0.9),
                     answer_favouring(A_CHOICE_QUESTION.model_copy(update={"options": ("first", "fourth")}),
                                      "fourth", 0.9)),
            prompt_token_count=FAKE_PROMPT_TOKENS))

        # WHEN the call is made
        actual_response, _ = await _call(given_factory)

        # THEN expect no answers
        assert actual_response is None
