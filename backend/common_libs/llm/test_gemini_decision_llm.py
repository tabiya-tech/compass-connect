# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the Gemini Decisions API client, with the google-genai client mocked."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from common_libs.llm.decision_models import NO, YES, ChoiceQuestion, DecisionLLMConfig, YesNoQuestion
from common_libs.llm.gemini_decision_llm import GeminiDecisionLLM

A_YES_NO_QUESTION = YesNoQuestion(id="is_it", question="Is it?")
A_CHOICE_QUESTION = ChoiceQuestion(id="which", question="Which one?", options=("first", "second"),
                                   descriptions={"first": "the first one"})
A_MODEL = "given-decision-model"


def _response(answers: dict, total_input_tokens: int | None = 152):
    """What the API returns, shaped like the SDK's response."""
    return SimpleNamespace(answers=answers, usage=SimpleNamespace(total_input_tokens=total_input_tokens))


def _patch_client(given_response) -> tuple:
    """Patch the google-genai client, returning the patcher and the mock of decisions.create."""
    mock_create = AsyncMock(return_value=given_response)
    mock_client = MagicMock()
    mock_client.aio.decisions.create = mock_create
    return patch("common_libs.llm.gemini_decision_llm.get_genai_client", return_value=mock_client), mock_create


def _decision_llm(system_instructions: str | None = "the instructions") -> GeminiDecisionLLM:
    return GeminiDecisionLLM(system_instructions=system_instructions,
                             config=DecisionLLMConfig(language_model_name=A_MODEL))


class TestGeminiDecisionLLM:
    """Tests for `GeminiDecisionLLM.decide`."""

    @pytest.mark.asyncio
    async def test_sends_the_instructions_then_the_context_and_every_question(self):
        # GIVEN the API answers
        given_patcher, given_create = _patch_client(_response({}))
        given_instructions = "the instructions"
        given_context = "the context"

        # WHEN the decision model is asked both questions
        with given_patcher:
            await _decision_llm(given_instructions).decide(context=given_context,
                                                           questions=[A_YES_NO_QUESTION, A_CHOICE_QUESTION])

        # THEN expect one call to the named model
        given_create.assert_awaited_once()
        actual_request = given_create.await_args.kwargs
        assert actual_request["model"] == A_MODEL
        # AND expect the instructions to lead the shared input, followed by the context
        assert actual_request["input"] == [{"type": "text", "text": given_instructions},
                                           {"type": "text", "text": given_context}]
        # AND expect a yes/no question to be asked as a noul question
        assert actual_request["questions"][A_YES_NO_QUESTION.id] == {"type": "noul",
                                                                     "instructions": A_YES_NO_QUESTION.question}
        # AND expect a choice question to describe every option, by its own name when it has no description
        assert actual_request["questions"][A_CHOICE_QUESTION.id] == {
            "type": "choice",
            "instructions": A_CHOICE_QUESTION.question,
            "criteria": {"first": A_CHOICE_QUESTION.descriptions["first"], "second": "second"},
        }

    @pytest.mark.asyncio
    async def test_sends_only_the_context_when_there_are_no_instructions(self):
        # GIVEN the API answers
        given_patcher, given_create = _patch_client(_response({}))

        # WHEN a decision model without instructions is asked
        with given_patcher:
            await _decision_llm(None).decide(context="the context", questions=[A_YES_NO_QUESTION])

        # THEN expect the context alone as the input
        assert given_create.await_args.kwargs["input"] == [{"type": "text", "text": "the context"}]

    @pytest.mark.asyncio
    async def test_reads_the_probabilities_of_every_answer(self):
        # GIVEN the API answers a yes/no question with the probability of true, and a choice question
        given_noul = 0.8
        given_probabilities = {"first": 0.3, "second": 0.7}
        given_patcher, _ = _patch_client(_response({
            A_YES_NO_QUESTION.id: SimpleNamespace(type="noul", noul=given_noul, confidence=given_noul),
            A_CHOICE_QUESTION.id: SimpleNamespace(type="choice", choice="second", confidence=0.7,
                                                  probabilities=given_probabilities),
        }))

        # WHEN the decision model is asked
        with given_patcher:
            actual_response = await _decision_llm().decide(context="the context",
                                                           questions=[A_YES_NO_QUESTION, A_CHOICE_QUESTION])

        # THEN expect yes to be the probability of true, and no its complement
        actual_yes_no = actual_response.answer_to(A_YES_NO_QUESTION.id)
        assert actual_yes_no.probability_of(YES) == given_noul
        assert actual_yes_no.probability_of(NO) == pytest.approx(1 - given_noul)
        # AND expect the probabilities of the choice as the API gave them
        assert actual_response.answer_to(A_CHOICE_QUESTION.id).probabilities == given_probabilities
        # AND expect the input tokens of the call
        assert actual_response.prompt_token_count == 152
        # AND expect every question to be answered
        assert actual_response.answers_all_of([A_YES_NO_QUESTION, A_CHOICE_QUESTION]) is True

    @pytest.mark.asyncio
    async def test_returns_no_answers_when_the_prompt_was_blocked(self):
        # GIVEN the API blocked the prompt, so it answered nothing
        given_patcher, _ = _patch_client(SimpleNamespace(answers=None, usage=None,
                                                         prompt_feedback=SimpleNamespace(block_reason="safety")))

        # WHEN the decision model is asked
        with given_patcher:
            actual_response = await _decision_llm().decide(context="the context", questions=[A_YES_NO_QUESTION])

        # THEN expect no answers, which the caller treats as a failed call
        assert actual_response.answers == ()
        assert actual_response.answers_all_of([A_YES_NO_QUESTION]) is False
        assert actual_response.prompt_token_count == 0
