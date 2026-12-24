# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the model resolution of the two harness agents."""
import pytest

from app.agent.config import ModelTier
from app.conversation_flows._test_doubles import load_bundle, with_flow_overrides
from app.conversation_flows.llm.model_resolution import (
    DEFAULT_MODEL_TIER_BY_AGENT,
    DEFAULT_TEMPERATURE_BY_AGENT,
    EFFORT_TO_MODEL_TIER,
    MAX_OUTPUT_TOKENS,
    ConversationFlowAgent,
    resolve_llm_config,
)
from app.conversation_flows.config.schemas import ModelEffort


def _flow_with_models(models: dict | None):
    """The bundled flow with its ``models`` block replaced."""
    return with_flow_overrides(load_bundle(), models=models).flow.config


class TestResolveLLMConfig:
    """Tests for `resolve_llm_config`."""

    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_falls_back_to_the_deployment_defaults_when_the_flow_overrides_nothing(self, given_agent: ConversationFlowAgent):
        # GIVEN a flow that declares no model overrides at all
        given_flow = _flow_with_models(None)

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect no model name, so the deployment's model for the tier is used
        assert actual_config.language_model_name is None
        # AND expect the tier and the temperature the harness defaults to for that agent
        assert actual_config.model_tier == DEFAULT_MODEL_TIER_BY_AGENT[given_agent]
        assert actual_config.generation_config["temperature"] == DEFAULT_TEMPERATURE_BY_AGENT[given_agent]

    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_falls_back_to_the_deployment_defaults_when_the_flow_overrides_only_the_other_agent(
            self, given_agent: ConversationFlowAgent):
        # GIVEN a flow that overrides the model of the other agent only
        other_agent = "interviewer" if given_agent == "extractor" else "extractor"
        given_flow = _flow_with_models({other_agent: {"model": "some-other-model"}})

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect the other agent's model not to leak into it
        assert actual_config.language_model_name is None
        assert actual_config.model_tier == DEFAULT_MODEL_TIER_BY_AGENT[given_agent]

    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_uses_the_model_the_flow_names(self, given_agent: ConversationFlowAgent):
        # GIVEN a flow that names a model for the agent
        given_flow = _flow_with_models({given_agent: {"model": "given-model"}})

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect that model to be used as it is, instead of resolving the tier
        assert actual_config.language_model_name == "given-model"

    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_uses_the_temperature_the_flow_sets(self, given_agent: ConversationFlowAgent):
        # GIVEN a flow that sets a temperature for the agent
        given_flow = _flow_with_models({given_agent: {"temperature": 0.7}})

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect that temperature, and the output ceiling of every harness call
        assert actual_config.generation_config["temperature"] == 0.7
        assert actual_config.generation_config["max_output_tokens"] == MAX_OUTPUT_TOKENS

    @pytest.mark.parametrize("given_effort, expected_tier", [
        ("low", ModelTier.DEFAULT),
        ("medium", ModelTier.REASONING),
        ("high", ModelTier.DEEP_REASONING),
    ])
    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_maps_the_effort_the_flow_sets_to_a_capability_tier(self, given_agent: ConversationFlowAgent,
                                                                given_effort: ModelEffort, expected_tier: ModelTier):
        # GIVEN a flow that asks for a given effort from the agent
        given_flow = _flow_with_models({given_agent: {"effort": given_effort}})

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect the tier that effort maps to
        assert actual_config.model_tier == expected_tier
        assert EFFORT_TO_MODEL_TIER[given_effort] == expected_tier

    @pytest.mark.parametrize("given_agent", ["extractor", "interviewer"])
    def test_always_asks_for_json(self, given_agent: ConversationFlowAgent):
        # GIVEN the bundled flow
        given_flow = load_bundle().flow.config

        # WHEN the config of the agent is resolved
        actual_config = resolve_llm_config(given_agent, given_flow)

        # THEN expect it to ask for JSON, whichever provider it ends up running on
        assert actual_config.generation_config["response_mime_type"] == "application/json"

    def test_resolves_the_two_agents_of_the_bundled_flow_as_the_flow_declares_them(self):
        # GIVEN the bundled flow, which tunes its two agents differently
        given_flow = load_bundle().flow.config

        # WHEN the config of each agent is resolved
        actual_extractor_config = resolve_llm_config("extractor", given_flow)
        actual_interviewer_config = resolve_llm_config("interviewer", given_flow)

        # THEN expect the extraction call to be reproducible and the phrasing call to vary
        assert actual_extractor_config.generation_config["temperature"] == 0.0
        assert actual_interviewer_config.generation_config["temperature"] == 1.0
        # AND expect the phrasing call to run on the tier its declared effort maps to
        assert actual_interviewer_config.model_tier == EFFORT_TO_MODEL_TIER["medium"]
