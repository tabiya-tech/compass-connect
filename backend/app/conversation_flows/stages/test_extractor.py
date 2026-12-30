# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 2, the Extractor."""
import inspect
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.app_config import set_application_config
from app.conversation_flows._test_doubles import (
    A_TRANSCRIPT,
    AN_ANSWER,
    AN_EXPERIENCE_TITLE,
    AN_EXPERIENCE_TYPE,
    FakeLLMFactory,
    load_bundle,
    state_with_one_experience,
    with_flow_overrides,
)
from app.conversation_flows.llm.model_resolution import resolve_llm_config
from app.conversation_flows.protocols import Extractor
from app.conversation_flows.stages.extractor import ERROR_TURN_RESULT, LLMExtractor, build_output_model
from app.conversation_flows.state import ConversationFlowState
from common_libs.llm.anthropic_llm import _json_schema_for_tool
from common_libs.llm.factory import get_llm
from common_libs.llm.generative_models import response_format_for

PROMPT_MODULES = ("extractor_prompt.py", "interviewer_prompt.py", "extractor_decision_input.py",
                  "guardrails_decision_input.py", "transcript.py", "ledger.py")
"""The prompt builders. None of them may contain text that belongs in a spec file."""


def _empty_state() -> ConversationFlowState:
    """A fresh session on the bundled lite flow, with nothing recorded yet."""
    return ConversationFlowState.new(session_id=1, bundle=load_bundle())


def _answer(reasoning: str = "The person named one piece of work.",
            intent: str = "PROVIDED_TARGET_INFO",
            tool_calls: list[dict] | None = None) -> str:
    """What the model would have answered, as the JSON its structured output produces."""
    return json.dumps({"reasoning": reasoning, "intent": intent, "tool_calls": tool_calls or []})


AN_ADD_CALL = {"tool": "add_experience",
               "title": AN_EXPERIENCE_TITLE,
               "experience_type": AN_EXPERIENCE_TYPE,
               "responsibilities": ["I cleaned the seats and the windows"]}


class TestLLMExtractorContract:
    """Tests that the Extractor is the Stage 2 the orchestrator expects."""

    def test_satisfies_the_extractor_protocol(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN an Extractor is built from it
        actual_extractor: Extractor = LLMExtractor(given_bundle, llm_factory=FakeLLMFactory())

        # THEN expect it to extract the way the protocol declares
        assert _parameters_of(actual_extractor.extract) == _parameters_of(Extractor.extract, skip_self=True)

    def test_no_prompt_builder_holds_text_that_belongs_in_a_spec(self):
        # GIVEN the prompt builders and the spec values of the bundled flow
        given_bundle = load_bundle()
        given_prompts_dir = Path(__file__).parent / "prompts"
        given_spec_values = [
            *given_bundle.experience_types.config.type_ids,
            *(topic.id for topic in given_bundle.flow.config.topics),
            *(topic.label for topic in given_bundle.flow.config.topics),
            *given_bundle.region_context.config.glossary,
            given_bundle.region_context.config.region,
        ]

        # WHEN each prompt builder is read
        for module_name in PROMPT_MODULES:
            source = (given_prompts_dir / module_name).read_text(encoding="utf-8")

            # THEN expect none of the spec's own values to be written into it
            for spec_value in given_spec_values:
                assert spec_value not in source, f"{module_name} hardcodes the spec value {spec_value!r}"


class TestSchemaNarrowing:
    """Tests that the output schema is narrowed to the pinned specs."""

    def test_accepts_a_type_the_spec_declares(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN an answer uses a declared type
        actual_output = given_model.model_validate_json(_answer(tool_calls=[AN_ADD_CALL]))

        # THEN expect it to validate
        assert actual_output.tool_calls[0].experience_type == AN_EXPERIENCE_TYPE

    def test_accepts_the_reserved_unknown_type(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN an answer leaves the type open
        actual_output = given_model.model_validate_json(
            _answer(tool_calls=[{**AN_ADD_CALL, "experience_type": "UNKNOWN"}]))

        # THEN expect it to validate, because a type that is not yet settled is a valid outcome
        assert actual_output.tool_calls[0].experience_type == "UNKNOWN"

    def test_rejects_a_type_the_spec_does_not_declare(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN an answer invents a type
        # THEN expect it to be rejected before it can reach Stage 3
        with pytest.raises(ValidationError):
            given_model.model_validate_json(_answer(tool_calls=[{**AN_ADD_CALL, "experience_type": "MADE_UP_TYPE"}]))

    def test_rejects_a_topic_the_flow_does_not_declare(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN an answer marks a topic that does not exist as covered
        # THEN expect it to be rejected
        with pytest.raises(ValidationError):
            given_model.model_validate_json(_answer(intent="NO_MORE_INFO", tool_calls=[
                {"tool": "mark_topic_covered", "topic": "made_up_topic", "reason": "none_reported"}]))

    def test_offers_no_topic_tool_for_a_flow_without_topics(self):
        # GIVEN a flow with no topics at all
        given_bundle = with_flow_overrides(load_bundle(),
                                           topics=(),
                                           opener={"ask_mode": "adapted", "question": "What work have you done?"})

        # WHEN the schema is built
        actual_schema = json.dumps(build_output_model(given_bundle).model_json_schema())

        # THEN expect the tool to mark a topic covered not to be offered at all
        assert "mark_topic_covered" not in actual_schema

    def test_tells_the_provider_every_tool_call_must_name_its_tool(self):
        # GIVEN the schema of the bundled flow, as it is sent to the provider
        given_schema = build_output_model(load_bundle()).model_json_schema()

        # WHEN the tool calls it offers are read
        actual_calls = {name: definition for name, definition in given_schema["$defs"].items()
                        if "tool" in definition.get("properties", {})}

        # THEN expect each of the four tools to be offered
        assert len(actual_calls) == 4
        # AND expect each to require `tool`, because the calls are told apart by it and one without it cannot be parsed
        for name, definition in actual_calls.items():
            assert "tool" in definition.get("required", []), f"{name} does not require `tool`"

    def test_accepts_the_details_of_an_experience_and_does_not_require_them(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN one answer adds an experience with its details, and another adds it without
        given_details = {"company": "City Garage", "location": "Kisumu", "timeline": "2019 to 2021"}
        actual_with_details = given_model.model_validate_json(_answer(tool_calls=[{**AN_ADD_CALL, **given_details}]))
        actual_without_details = given_model.model_validate_json(_answer(tool_calls=[AN_ADD_CALL]))

        # THEN expect both to be accepted, with the details left empty when they were not given
        assert actual_with_details.tool_calls[0].model_dump(include=set(given_details)) == given_details
        assert actual_without_details.tool_calls[0].model_dump(include=set(given_details)) == dict.fromkeys(given_details)

    def test_rejects_a_tool_call_that_does_not_name_its_tool(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN an answer leaves `tool` out of a call
        given_call = {key: value for key, value in AN_ADD_CALL.items() if key != "tool"}

        # THEN expect it to be rejected
        with pytest.raises(ValidationError):
            given_model.model_validate_json(_answer(tool_calls=[given_call]))

    def test_the_schema_is_built_once_per_bundle(self):
        # GIVEN the same bundle, loaded twice
        given_bundle = load_bundle()
        given_same_bundle = load_bundle()

        # WHEN the schema is built for each
        actual_model = build_output_model(given_bundle)
        actual_same_model = build_output_model(given_same_bundle)

        # THEN expect the same model, not a fresh one per turn
        assert actual_model is actual_same_model

    def test_a_changed_bundle_gets_its_own_schema(self):
        # GIVEN a bundle, and the same bundle with fewer topics
        given_bundle = load_bundle()
        given_changed_bundle = with_flow_overrides(given_bundle, topics=given_bundle.flow.config.topics[:1])

        # WHEN the schema is built for each
        actual_model = build_output_model(given_bundle)
        actual_changed_model = build_output_model(given_changed_bundle)

        # THEN expect two different models, each narrowed to its own topics
        assert actual_model is not actual_changed_model
        assert given_bundle.flow.config.topic_ids[-1] not in json.dumps(actual_changed_model.model_json_schema())

    def test_asks_for_the_reasoning_before_anything_else(self):
        # GIVEN the schema of the bundled flow
        given_model = build_output_model(load_bundle())

        # WHEN its fields are read in order
        actual_fields = list(given_model.model_fields)

        # THEN expect the reasoning first, so classification is settled before any call is emitted
        assert actual_fields[0] == "reasoning"


class TestExtract:
    """Tests for one extraction turn."""

    @pytest.mark.asyncio
    async def test_returns_what_the_model_read_from_the_latest_answer(self):
        # GIVEN a model that reports one new experience
        given_factory = FakeLLMFactory(_answer(tool_calls=[AN_ADD_CALL]))
        given_extractor = LLMExtractor(load_bundle(), llm_factory=given_factory)

        # WHEN the answer is extracted from
        actual_result, actual_stats = await given_extractor.extract(state=_empty_state(),
                                                                    transcript=A_TRANSCRIPT,
                                                                    user_message=AN_ANSWER)

        # THEN expect the result in the harness's own types
        assert actual_result.intent == "PROVIDED_TARGET_INFO"
        assert actual_result.is_error_turn is False
        assert len(actual_result.tool_calls) == 1
        assert actual_result.tool_calls[0].tool == "add_experience"
        assert actual_result.tool_calls[0].title == AN_EXPERIENCE_TITLE
        # AND expect the cost of the call to be reported
        assert len(actual_stats) == 1

    @pytest.mark.asyncio
    async def test_sends_the_session_static_prompt_and_the_turn_input_separately(self):
        # GIVEN a model that reports nothing
        given_factory = FakeLLMFactory(_answer(intent="VAGUE_OR_OFF_TOPIC"))
        given_extractor = LLMExtractor(load_bundle(), llm_factory=given_factory)

        # WHEN two turns are extracted from
        await given_extractor.extract(state=_empty_state(), transcript=A_TRANSCRIPT, user_message=AN_ANSWER)
        await given_extractor.extract(state=state_with_one_experience(),
                                      transcript=[*A_TRANSCRIPT, ("And what else?", "Nothing else.")],
                                      user_message="Nothing else.")

        # THEN expect the same system prompt both times, so a provider can cache it
        assert given_factory.system_instructions[0] == given_factory.system_instructions[1]
        # AND expect the ledger of each turn in the user message of that turn only
        assert "exp_0" not in given_factory.user_messages[0]
        assert "exp_0" in given_factory.user_messages[1]

    @pytest.mark.asyncio
    async def test_returns_an_error_turn_when_the_model_never_answers_with_the_schema(self):
        # GIVEN a model that always answers with something unparseable
        given_factory = FakeLLMFactory("I am sorry, I cannot do that.")
        given_extractor = LLMExtractor(load_bundle(), llm_factory=given_factory)

        # WHEN the answer is extracted from
        actual_result, actual_stats = await given_extractor.extract(state=_empty_state(),
                                                                    transcript=A_TRANSCRIPT,
                                                                    user_message=AN_ANSWER)

        # THEN expect an empty result flagged as an error turn, so nothing is recorded
        assert actual_result == ERROR_TURN_RESULT
        # AND expect every attempt to be reported, so a failed turn still shows its cost
        assert len(actual_stats) == len(given_factory.user_messages) == 2

    @pytest.mark.asyncio
    async def test_returns_the_answer_of_the_second_attempt_when_the_first_does_not_parse(self):
        # GIVEN a model that answers badly once and then properly
        given_factory = FakeLLMFactory("I am sorry, I cannot do that.", _answer(tool_calls=[AN_ADD_CALL]))
        given_extractor = LLMExtractor(load_bundle(), llm_factory=given_factory)

        # WHEN the answer is extracted from
        actual_result, actual_stats = await given_extractor.extract(state=_empty_state(),
                                                                    transcript=A_TRANSCRIPT,
                                                                    user_message=AN_ANSWER)

        # THEN expect the turn to succeed
        assert actual_result.is_error_turn is False
        assert len(actual_result.tool_calls) == 1
        # AND expect both attempts to be reported
        assert len(actual_stats) == 2

    @pytest.mark.asyncio
    async def test_returns_an_error_turn_when_the_model_invents_an_experience_type(self):
        # GIVEN a model that answers with a type the spec does not declare
        given_factory = FakeLLMFactory(_answer(tool_calls=[{**AN_ADD_CALL, "experience_type": "MADE_UP_TYPE"}]))
        given_extractor = LLMExtractor(load_bundle(), llm_factory=given_factory)

        # WHEN the answer is extracted from
        actual_result, _ = await given_extractor.extract(state=_empty_state(),
                                                         transcript=A_TRANSCRIPT,
                                                         user_message=AN_ANSWER)

        # THEN expect the turn to fail cleanly rather than record a type Stage 3 cannot use
        assert actual_result.is_error_turn is True

    @pytest.mark.parametrize("given_provider", ["gemini", "anthropic"])
    def test_the_narrowed_schema_is_prepared_for_whichever_provider_is_configured(
            self, setup_application_config, given_provider: str):
        # GIVEN a deployment on one of the providers the backend supports
        set_application_config(setup_application_config.model_copy(
            update={"llm_provider": given_provider, "anthropic_api_key": "foo"}))
        given_bundle = load_bundle()
        given_extractor = LLMExtractor(given_bundle)

        # WHEN the LLM of that provider is built for the Extractor and asked for the narrowed schema
        given_llm = get_llm(system_instructions=given_extractor.system_prompt,
                            config=resolve_llm_config("extractor", given_bundle.flow.config))

        # THEN expect that provider's way of asking for structured output to carry the narrowed schema
        if given_provider == "gemini":
            actual_request = response_format_for(given_llm.generation_config, given_extractor.output_model)
            actual_schema = actual_request["schema"]
            assert actual_request["mime_type"] == "application/json"
        else:
            actual_schema = _json_schema_for_tool(given_extractor.output_model)
        assert "FORMAL_SECTOR_WAGED_EMPLOYMENT" in json.dumps(actual_schema)


def _parameters_of(method, *, skip_self: bool = False) -> list[tuple[str, object]]:
    """The names and kinds of a method's parameters, which is what a protocol pins down."""
    parameters = list(inspect.signature(method).parameters.values())
    return [(parameter.name, parameter.kind) for parameter in parameters[1 if skip_self else 0:]]


class TestAgainstARealModel:
    """
    One end-to-end check against a real model.

    Excluded from CI (see `AGENTS.md`): it needs credentials for the configured `LLM_PROVIDER` and it
    costs a call. Run it when the Extractor's prompt or its schema changes:
    `poetry run pytest app/conversation_flows/stages/test_extractor.py -m llm_integration`.
    """

    @pytest.mark.llm_integration
    @pytest.mark.asyncio
    async def test_a_real_model_answers_with_a_valid_extraction(
            self, setup_application_config):  # pylint: disable=unused-argument  # it configures the provider
        # GIVEN an Extractor on the bundled lite flow, calling the configured provider for real
        given_extractor = LLMExtractor(load_bundle())

        # WHEN a short answer naming one piece of work is extracted from
        actual_result, actual_stats = await given_extractor.extract(
            state=_empty_state(),
            transcript=[("What work have you done for someone else for pay?",
                         "I washed cars at a garage in town for two years.")],
            user_message="I washed cars at a garage in town for two years.")

        # THEN expect a usable result rather than the error-turn fallback
        assert actual_result.is_error_turn is False
        assert actual_result.intent == "PROVIDED_TARGET_INFO"
        # AND expect the work to have been recorded with a type the spec declares
        assert len(actual_result.tool_calls) == 1
        assert actual_result.tool_calls[0].tool == "add_experience"
        assert actual_result.tool_calls[0].experience_type in (
            *load_bundle().experience_types.config.type_ids, "UNKNOWN")
        # AND expect the call to have been made once
        assert len(actual_stats) == 1
