# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the provider-neutral decision model contract."""
import pytest
from pydantic import ValidationError

from app.app_config import ApplicationConfig, set_application_config
from common_libs.llm.decision_models import (
    DEFAULT_DECISION_MODEL,
    NO,
    YES,
    ChoiceQuestion,
    DecisionAnswer,
    DecisionLLMConfig,
    DecisionResponse,
    YesNoQuestion,
    resolve_decision_model_name,
)
from common_libs.llm.factory import get_decision_llm
from common_libs.llm.gemini_decision_llm import GeminiDecisionLLM

A_YES_NO_QUESTION = YesNoQuestion(id="is_it", question="Is it?")
A_CHOICE_QUESTION = ChoiceQuestion(id="which", question="Which one?", options=("first", "second"))


class TestQuestions:
    """Tests for the questions a decision model is asked."""

    def test_a_yes_no_question_is_answered_with_yes_or_no(self):
        # THEN expect the two options of a yes/no question
        assert A_YES_NO_QUESTION.options == (YES, NO)

    def test_a_choice_question_with_a_repeated_option_is_rejected(self):
        # WHEN a choice question repeats an option
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="distinct"):
            ChoiceQuestion(id="which", question="Which one?", options=("first", "first"))

    def test_a_choice_question_describing_an_option_it_does_not_offer_is_rejected(self):
        # WHEN a choice question describes an option it does not offer
        # THEN expect a validation error naming it
        with pytest.raises(ValidationError, match="third"):
            ChoiceQuestion(id="which", question="Which one?", options=("first", "second"),
                           descriptions={"third": "the third one"})

    def test_an_option_without_a_description_is_described_by_its_name(self):
        # GIVEN a choice question that describes only its first option
        given_question = ChoiceQuestion(id="which", question="Which one?", options=("first", "second"),
                                        descriptions={"first": "the first one"})

        # THEN expect the description of the first, and the name of the second
        assert given_question.description_of("first") == given_question.descriptions["first"]
        assert given_question.description_of("second") == "second"

    def test_a_choice_question_with_one_option_is_rejected(self):
        # WHEN a choice question offers a single option
        # THEN expect a validation error, because there is nothing to decide
        with pytest.raises(ValidationError):
            ChoiceQuestion(id="which", question="Which one?", options=("first",))


class TestDecisionResponse:
    """Tests for reading a decision model's answers."""

    def test_the_top_option_is_the_most_likely_one(self):
        # GIVEN an answer with one option more likely than the other
        given_answer = DecisionAnswer(question_id="which", probabilities={"first": 0.3, "second": 0.7})

        # THEN expect the more likely option and its probability
        assert given_answer.top == ("second", given_answer.probabilities["second"])
        # AND expect an option that was not reported to be impossible
        assert given_answer.probability_of("third") == 0.0

    def test_answers_all_of_the_questions_only_when_each_has_its_own_options(self):
        # GIVEN a response that answers both questions over their own options
        given_response = DecisionResponse(answers=(
            DecisionAnswer(question_id=A_YES_NO_QUESTION.id, probabilities={YES: 0.9, NO: 0.1}),
            DecisionAnswer(question_id=A_CHOICE_QUESTION.id, probabilities={"first": 0.5, "second": 0.5}),
        ), prompt_token_count=10)

        # THEN expect it to answer both, and to find each answer by its question
        assert given_response.answers_all_of([A_YES_NO_QUESTION, A_CHOICE_QUESTION]) is True
        assert given_response.answer_to(A_CHOICE_QUESTION.id) == given_response.answers[1]
        # AND expect it not to answer a question it has no answer for
        assert given_response.answers_all_of([YesNoQuestion(id="other", question="Other?")]) is False


class TestResolveDecisionModelName:
    """Tests for `resolve_decision_model_name`."""

    def test_uses_the_model_named_in_the_config(self):
        # GIVEN a config that names a model
        given_config = DecisionLLMConfig(language_model_name="given-decision-model")

        # THEN expect that model
        assert resolve_decision_model_name(given_config) == given_config.language_model_name

    def test_uses_the_deployment_model_when_the_config_names_none(self, setup_application_config: ApplicationConfig):
        # GIVEN a deployment that sets the decision model
        given_model = "deployment-decision-model"
        set_application_config(setup_application_config.model_copy(update={"llm_decision_model": given_model}))

        # THEN expect the deployment's model
        assert resolve_decision_model_name(DecisionLLMConfig()) == given_model
        set_application_config(setup_application_config)

    def test_uses_the_default_model_when_nothing_names_one(self, setup_application_config: ApplicationConfig):
        # GIVEN a deployment that does not set the decision model
        set_application_config(setup_application_config.model_copy(update={"llm_decision_model": None}))

        # THEN expect the default model
        assert resolve_decision_model_name(DecisionLLMConfig()) == DEFAULT_DECISION_MODEL
        set_application_config(setup_application_config)


class TestGetDecisionLLM:
    """Tests for `get_decision_llm`."""

    @pytest.mark.parametrize("given_provider", ["anthropic", "ollama"])
    def test_rejects_a_provider_without_a_decision_model(self, given_provider: str,
                                                         setup_application_config: ApplicationConfig):
        # GIVEN a deployment on a provider without a decision model
        set_application_config(setup_application_config.model_copy(update={"llm_provider": given_provider}))

        # WHEN a decision model is asked for
        # THEN expect an error naming the provider
        with pytest.raises(ValueError, match=given_provider):
            get_decision_llm()
        set_application_config(setup_application_config)

    def test_returns_the_gemini_decision_model_on_gemini(self, setup_application_config: ApplicationConfig):
        # GIVEN a deployment on gemini
        set_application_config(setup_application_config.model_copy(update={"llm_provider": "gemini"}))
        given_config = DecisionLLMConfig(language_model_name="given-decision-model")

        # WHEN a decision model is asked for
        actual_decision_llm = get_decision_llm(system_instructions="the instructions", config=given_config)

        # THEN expect the Gemini decision model, on the configured model
        assert isinstance(actual_decision_llm, GeminiDecisionLLM)
        assert actual_decision_llm.model_name == given_config.language_model_name
        set_application_config(setup_application_config)
