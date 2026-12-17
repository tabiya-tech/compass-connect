# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for Stage 5, the Interviewer."""
import inspect
import json

import pytest

from app.conversation_flows._test_doubles import (
    A_TRANSCRIPT,
    AN_EXPERIENCE_ID,
    FakeLLMFactory,
    adapted_directive,
    fixed_directive,
    load_bundle,
    state_with_one_experience,
)
from app.conversation_flows.protocols import Interviewer
from app.conversation_flows.stages.interviewer import EMPTY_OUTPUT, LLMInterviewer


def _answer(message: str, **extra) -> str:
    """What the model would have answered, as the JSON its structured output produces."""
    return json.dumps({"reasoning": "The move asks about one experience.", "message": message, **extra})


class TestLLMInterviewerContract:
    """Tests that the Interviewer is the Stage 5 the orchestrator expects."""

    def test_satisfies_the_interviewer_protocol(self):
        # GIVEN the bundled lite flow
        given_bundle = load_bundle()

        # WHEN an Interviewer is built from it
        actual_interviewer: Interviewer = LLMInterviewer(given_bundle, llm_factory=FakeLLMFactory())

        # THEN expect it to compose the way the protocol declares
        assert _parameters_of(actual_interviewer.compose) == _parameters_of(Interviewer.compose, skip_self=True)


class TestFixedMoves:
    """Tests for the fast path: a move whose wording the flow already wrote."""

    @pytest.mark.asyncio
    async def test_returns_the_wording_of_the_flow_without_calling_the_model(self):
        # GIVEN a move that carries its canonical wording
        given_factory = FakeLLMFactory()
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased
        actual_output, actual_stats = await given_interviewer.compose(state=state_with_one_experience(),
                                                                      directive=fixed_directive(),
                                                                      transcript=A_TRANSCRIPT)

        # THEN expect that wording, verbatim
        assert actual_output.message == "What have you done on your own to earn money?"
        # AND expect no LLM call at all, which is the point of a fixed move
        assert given_factory.call_count == 0
        assert actual_stats == []

    @pytest.mark.asyncio
    async def test_returns_an_empty_message_when_a_fixed_move_has_no_wording(self):
        # GIVEN a fixed move with no canonical text, which is a flow that cannot phrase itself
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=FakeLLMFactory())

        # WHEN the move is phrased
        actual_output, _ = await given_interviewer.compose(state=state_with_one_experience(),
                                                           directive=fixed_directive(base_text=None),
                                                           transcript=A_TRANSCRIPT)

        # THEN expect an empty message, which Stage 6 rejects the same way it rejects a failed call
        assert actual_output.message == ""


class TestAdaptedMoves:
    """Tests for the LLM path: a move the Interviewer phrases itself."""

    @pytest.mark.asyncio
    async def test_returns_the_message_the_model_wrote(self):
        # GIVEN a model that phrases the move
        given_factory = FakeLLMFactory(_answer("What did you do when you washed the cars?"))
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased
        actual_output, actual_stats = await given_interviewer.compose(state=state_with_one_experience(),
                                                                      directive=adapted_directive(),
                                                                      transcript=A_TRANSCRIPT)

        # THEN expect the message it wrote
        assert actual_output.message == "What did you do when you washed the cars?"
        # AND expect the cost of the call to be reported
        assert len(actual_stats) == 1

    @pytest.mark.asyncio
    async def test_carries_the_breadth_fields_the_model_filled_in(self):
        # GIVEN a model that answers a breadth move and says the phase is done
        given_factory = FakeLLMFactory(_answer("What other work have you done?",
                                               target_experience_id=AN_EXPERIENCE_ID, breadth_done=True))
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased
        actual_output, _ = await given_interviewer.compose(state=state_with_one_experience(),
                                                           directive=adapted_directive(action="ASK_BREADTH"),
                                                           transcript=A_TRANSCRIPT)

        # THEN expect both fields to reach the planner
        assert actual_output.target_experience_id == AN_EXPERIENCE_ID
        assert actual_output.breadth_done is True

    @pytest.mark.asyncio
    async def test_sends_the_session_static_prompt_and_the_turn_input_separately(self):
        # GIVEN a model that phrases every move the same way
        given_factory = FakeLLMFactory(_answer("What did you do there?"))
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN two moves are phrased
        await given_interviewer.compose(state=state_with_one_experience(), directive=adapted_directive(), transcript=A_TRANSCRIPT)
        await given_interviewer.compose(state=state_with_one_experience(), directive=adapted_directive(action="ASK_BREADTH"),
                                        transcript=A_TRANSCRIPT)

        # THEN expect the same system prompt both times, so a provider can cache it
        assert given_factory.system_instructions[0] == given_factory.system_instructions[1]
        # AND expect each move to be named in the user message of its own turn
        assert "ASK_DEPTH" in given_factory.user_messages[0]
        assert "ASK_BREADTH" in given_factory.user_messages[1]

    @pytest.mark.asyncio
    async def test_passes_on_why_the_previous_attempt_was_rejected(self):
        # GIVEN a model that phrases the move
        given_factory = FakeLLMFactory(_answer("What did you do there?"))
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased again after Stage 6 rejected the first attempt
        await given_interviewer.compose(state=state_with_one_experience(),
                                        directive=adapted_directive(),
                                        transcript=A_TRANSCRIPT,
                                        retry_feedback="You repeated a question you already asked.")

        # THEN expect the reason to be in what the model is asked
        assert "You repeated a question you already asked." in given_factory.user_messages[0]

    @pytest.mark.asyncio
    async def test_returns_an_empty_message_when_the_model_never_answers_with_the_schema(self):
        # GIVEN a model that always answers with something unparseable
        given_factory = FakeLLMFactory("Sure, here is a question!")
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased
        actual_output, actual_stats = await given_interviewer.compose(state=state_with_one_experience(),
                                                                      directive=adapted_directive(),
                                                                      transcript=A_TRANSCRIPT)

        # THEN expect an empty message, so Stage 6 falls back to the phase fallback
        assert actual_output == EMPTY_OUTPUT
        # AND expect every attempt to be reported, so a failed turn still shows its cost
        assert len(actual_stats) == len(given_factory.user_messages) == 2

    @pytest.mark.asyncio
    async def test_returns_the_message_of_the_second_attempt_when_the_first_does_not_parse(self):
        # GIVEN a model that answers badly once and then properly
        given_factory = FakeLLMFactory("Sure, here is a question!", _answer("What did you do there?"))
        given_interviewer = LLMInterviewer(load_bundle(), llm_factory=given_factory)

        # WHEN the move is phrased
        actual_output, actual_stats = await given_interviewer.compose(state=state_with_one_experience(),
                                                                      directive=adapted_directive(),
                                                                      transcript=A_TRANSCRIPT)

        # THEN expect the message of the second attempt
        assert actual_output.message == "What did you do there?"
        assert len(actual_stats) == 2


def _parameters_of(method, *, skip_self: bool = False) -> list[tuple[str, object]]:
    """The names and kinds of a method's parameters, which is what a protocol pins down."""
    parameters = list(inspect.signature(method).parameters.values())
    return [(parameter.name, parameter.kind) for parameter in parameters[1 if skip_self else 0:]]


class TestAgainstARealModel:
    """
    One end-to-end check against a real model.

    Excluded from CI (see `AGENTS.md`): it needs credentials for the configured `LLM_PROVIDER` and it
    costs a call. Run it when the Interviewer's prompt changes:
    `poetry run pytest app/conversation_flows/stages/test_interviewer.py -m llm_integration`.
    """

    @pytest.mark.llm_integration
    @pytest.mark.asyncio
    async def test_a_real_model_answers_with_a_valid_message(
            self, setup_application_config):  # pylint: disable=unused-argument  # it configures the provider
        # GIVEN an Interviewer on the bundled lite flow, calling the configured provider for real
        given_interviewer = LLMInterviewer(load_bundle())

        # WHEN a depth move about one experience is phrased
        actual_output, actual_stats = await given_interviewer.compose(
            state=state_with_one_experience(),
            directive=adapted_directive(guidance_override="Ask what the person actually did in this work."),
            transcript=A_TRANSCRIPT)

        # THEN expect one question, rather than the empty fallback
        assert actual_output.message.strip() != ""
        assert actual_output.message.count("?") == 1
        # AND expect the call to have been made once
        assert len(actual_stats) == 1
