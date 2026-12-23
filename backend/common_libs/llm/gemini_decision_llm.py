"""
:class:`GeminiDecisionLLM`: the Gemini Decisions API (beta) behind :class:`~common_libs.llm.decision_models.DecisionLLM`.

The API answers closed-set questions about a shared input with calibrated probabilities and no output tokens
(see https://aistudio.google.com/api-reference/decisions). It is called through the same google-genai client as
the generative models, on Vertex AI, so it uses the deployment's service account like every other Gemini call.

The API has no system instructions. They are sent as the first block of the shared input instead, which is
evaluated once for every question, and which stays the same across the turns of a session.
"""
from collections.abc import Sequence
from typing import Any

from common_libs.llm.decision_models import (
    NO,
    YES,
    ChoiceQuestion,
    DecisionAnswer,
    DecisionLLM,
    DecisionLLMConfig,
    DecisionResponse,
    YesNoQuestion,
    resolve_decision_model_name,
)
from common_libs.llm.generative_models import get_genai_client


class GeminiDecisionLLM(DecisionLLM):
    """A Gemini decision model, such as ``gemini-decision-2``."""

    def __init__(self, *,
                 system_instructions: str | None = None,
                 config: DecisionLLMConfig = DecisionLLMConfig()) -> None:
        """
        :param system_instructions: Sent ahead of every context, see the module docstring.
        :param config: Which model to call, and where. The model name is resolved here, once.
        """
        self._system_instructions = system_instructions
        self._model_name = resolve_decision_model_name(config)
        self._location = config.location

    @property
    def model_name(self) -> str:
        """The decision model this instance calls."""
        return self._model_name

    async def decide(self, *,
                     context: str,
                     questions: Sequence[YesNoQuestion | ChoiceQuestion]) -> DecisionResponse:
        response = await get_genai_client(self._location).aio.decisions.create(
            model=self._model_name,
            input=build_input(self._system_instructions, context),
            questions={question.id: to_api_question(question) for question in questions},
        )
        usage = getattr(response, "usage", None)
        return DecisionResponse(
            # A blocked prompt comes back with no answers, which the caller treats as a failed call.
            answers=tuple(from_api_answer(question_id, answer)
                          for question_id, answer in (response.answers or {}).items()),
            prompt_token_count=(usage.total_input_tokens or 0) if usage else 0,
        )


def build_input(system_instructions: str | None, context: str) -> list[dict[str, str]]:
    """The shared input: the instructions first, so the stable part leads, then the context."""
    texts = [system_instructions, context] if system_instructions else [context]
    return [{"type": "text", "text": text} for text in texts]


def to_api_question(question: YesNoQuestion | ChoiceQuestion) -> dict[str, Any]:
    """``question`` as the API takes it."""
    if isinstance(question, YesNoQuestion):
        return {"type": "noul", "instructions": question.question}
    return {"type": "choice",
            "instructions": question.question,
            "criteria": {option: question.description_of(option) for option in question.options}}


def from_api_answer(question_id: str, answer: Any) -> DecisionAnswer:
    """
    One answer of the API as a :class:`DecisionAnswer`.

    A yes/no answer carries only ``noul``, the probability of ``true``, so ``no`` is its complement.

    :raises ValueError: When the answer is of a type no question here asks for.
    """
    if answer.type == "noul":
        return DecisionAnswer(question_id=question_id, probabilities={YES: answer.noul, NO: 1 - answer.noul})
    if answer.type == "choice":
        return DecisionAnswer(question_id=question_id, probabilities=dict(answer.probabilities))
    raise ValueError(f"The decision model answered question '{question_id}' with an unexpected type '{answer.type}'")
