"""
Decision models: LLMs that answer closed-set questions with a probability per option instead of generated text.

A generative call is the right tool when a stage needs free text (a title in the person's own words, a
question to ask). When a stage only needs to pick from a known set (is this a stop request? which of these
types is it?), a decision model answers in one batched call, with no output tokens, and with probabilities a
stage can threshold on, so it acts only on the answers it is confident about.

This module is the provider-neutral contract, in the same shape as :class:`~common_libs.llm.models_utils.LLM`:

- :data:`DecisionQuestion` (a :class:`YesNoQuestion` or a :class:`ChoiceQuestion`) is what is asked.
- :class:`DecisionLLM` answers a batch of them about one context with a :class:`DecisionResponse`.
- :func:`~common_libs.llm.factory.get_decision_llm` builds the one the deployment is configured with.
"""
from abc import ABC, abstractmethod
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, model_validator

from common_libs.llm.models_utils import DEFAULT_VERTEX_API_GEN_AI_REGION

DEFAULT_DECISION_MODEL = "gemini-decision-2"
"""The decision model used when the deployment does not set ``LLM_DECISION_MODEL``."""

YES = "yes"
NO = "no"


class _StrictBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class YesNoQuestion(_StrictBase):
    """A question answered with ``yes`` or ``no``."""
    id: str = Field(min_length=1)
    """Names the question in the batch, so its answer can be found in the response."""
    question: str = Field(min_length=1)

    @property
    def options(self) -> tuple[str, ...]:
        """The two answers, in the order they are reported."""
        return YES, NO


class ChoiceQuestion(_StrictBase):
    """A question answered with exactly one of ``options``."""
    id: str = Field(min_length=1)
    """Names the question in the batch, so its answer can be found in the response."""
    question: str = Field(min_length=1)
    options: tuple[str, ...] = Field(min_length=2)
    descriptions: dict[str, str] = Field(default_factory=dict)
    """What each option means, keyed by option. An option without one is described by its own name."""

    @model_validator(mode="after")
    def _options_are_distinct(self) -> "ChoiceQuestion":
        if len(set(self.options)) != len(self.options):
            raise ValueError(f"the options of question '{self.id}' must be distinct")
        if unknown := set(self.descriptions) - set(self.options):
            raise ValueError(f"question '{self.id}' describes options it does not offer: {sorted(unknown)}")
        return self

    def description_of(self, option: str) -> str:
        """What ``option`` means: its description, else its own name."""
        return self.descriptions.get(option) or option


DecisionQuestion = YesNoQuestion | ChoiceQuestion
"""One closed-set question."""


class DecisionAnswer(_StrictBase):
    """The model's answer to one question: a probability for each of its options."""
    question_id: str
    probabilities: dict[str, float]
    """Option -> probability. The probabilities of one answer add up to about 1."""

    @property
    def top(self) -> tuple[str, float]:
        """The most likely option and its probability."""
        option = max(self.probabilities, key=self.probabilities.__getitem__)
        return option, self.probabilities[option]

    def probability_of(self, option: str) -> float:
        """The probability of ``option``, or ``0.0`` when the model did not report it."""
        return self.probabilities.get(option, 0.0)


class DecisionResponse(_StrictBase):
    """The answers to one batch of questions."""
    answers: tuple[DecisionAnswer, ...]
    prompt_token_count: int
    """The number of tokens in the context and the questions. A decision call generates no output tokens."""

    def answer_to(self, question_id: str) -> DecisionAnswer | None:
        """The answer to the question named ``question_id``, or ``None`` when it is missing."""
        return next((answer for answer in self.answers if answer.question_id == question_id), None)

    def answers_all_of(self, questions: Sequence[DecisionQuestion]) -> bool:
        """Whether every question has an answer over exactly its own options."""
        for question in questions:
            answer = self.answer_to(question.id)
            if answer is None or set(answer.probabilities) != set(question.options):
                return False
        return True


class DecisionLLMConfig(_StrictBase):
    """Configuration for a decision model."""
    language_model_name: str | None = None
    """An explicit model name. When unset, the deployment's ``LLM_DECISION_MODEL`` is used."""
    location: str = DEFAULT_VERTEX_API_GEN_AI_REGION


class DecisionLLM(ABC):
    """A model that answers closed-set questions about a context."""

    @abstractmethod
    async def decide(self, *,
                     context: str,
                     questions: Sequence[DecisionQuestion]) -> DecisionResponse:
        """
        Answer every question in ``questions`` about ``context``, in one call.

        :param context: What the questions are about, for example a transcript.
        :param questions: The questions, each with a distinct ``id``.
        :return: A probability for every option of every question.
        :raises Exception: When the provider fails. Callers on the conversation path catch it and fall back.
        """
        raise NotImplementedError()


def resolve_decision_model_name(config: DecisionLLMConfig) -> str:
    """
    The decision model ``config`` runs on: its explicit name, else ``LLM_DECISION_MODEL``, else
    :data:`DEFAULT_DECISION_MODEL`.

    Reads ``ApplicationConfig`` at call time, as :func:`~common_libs.llm.models_utils.resolve_model_name` does,
    and uses the default when it is not set (e.g. scripts, unit tests).
    """
    if config.language_model_name:
        return config.language_model_name
    from app.app_config import get_application_config  # pylint: disable=import-outside-toplevel  # read at call time

    try:
        configured_model = get_application_config().llm_decision_model
    except RuntimeError:
        configured_model = None
    return configured_model or DEFAULT_DECISION_MODEL
