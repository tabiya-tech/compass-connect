"""
Which model, temperature and capability tier each LLM stage runs on.

Resolution has two layers, the deployment first and the flow on top of it:

1. The deployment defaults: the capability tier of the agent is resolved to a concrete model name by
   :func:`~common_libs.llm.models_utils.resolve_model_name`, which reads ``ApplicationConfig``
   (``llm_default_model``, ``llm_reasoning_model``, ``llm_deep_reasoning_model``) at call time. This is
   how every other agent in the backend picks its model.
2. The flow's ``models.<agent>`` block: an explicit ``model`` name, a ``temperature`` and an ``effort``,
   each of which overrides the layer below it when it is set.

``effort`` is the flow-facing, provider-neutral name for "how much thinking this call needs". It maps
onto the backend's existing capability tiers, so a flow never names a provider or a model family.
"""
from typing import Literal

from app.agent.config import ModelTier
from app.conversation_flows.config.schemas import AgentModelConfig, FlowConfig, ModelEffort
from common_libs.llm.models_utils import JSON_GENERATION_CONFIG, LLMConfig

ConversationFlowAgent = Literal["extractor", "interviewer"]
"""The two agents of the harness that call an LLM: Stage 2 and Stage 5."""

EFFORT_TO_MODEL_TIER: dict[ModelEffort, ModelTier] = {
    "low": ModelTier.DEFAULT,
    "medium": ModelTier.REASONING,
    "high": ModelTier.DEEP_REASONING,
}
"""``models.<agent>.effort`` -> the capability tier the call runs on."""

DEFAULT_MODEL_TIER_BY_AGENT: dict[ConversationFlowAgent, ModelTier] = {
    "extractor": ModelTier.DEFAULT,
    "interviewer": ModelTier.DEFAULT,
}
"""The tier an agent runs on when its flow sets no ``effort``. Both agents are on the conversation path."""

DEFAULT_TEMPERATURE_BY_AGENT: dict[ConversationFlowAgent, float] = {
    "extractor": 0.0,
    "interviewer": 0.5,
}
"""
The temperature an agent runs on when its flow sets no ``temperature``.

Extraction is a classification task and must be reproducible, so it defaults to ``0.0``. Phrasing
benefits from some variation, so the Interviewer defaults to the middle of the range.
"""

DEFAULT_TOP_P = 0.95
"""The ``top_p`` of every harness call, matching the generation configs in ``common_libs.llm``."""

MAX_OUTPUT_TOKENS = 4096
"""
The output budget of one harness call. Both agents answer with a small JSON object, so this is a
ceiling against a repetition trap rather than a target.
"""


def resolve_llm_config(agent: ConversationFlowAgent, flow: FlowConfig) -> LLMConfig:
    """
    The :class:`~common_libs.llm.models_utils.LLMConfig` one agent of ``flow`` runs with.

    The returned config always asks for JSON output. The response schema itself is passed per call,
    because the Extractor narrows its schema to the pinned specs (see ``stages/extractor.py``).

    :param agent: Which harness agent the config is for.
    :param flow: The pinned flow, whose ``models.<agent>`` block overrides the deployment defaults.
    :return: A config whose ``model_tier`` is resolved to a model name when the LLM is created, unless
        the flow named a model explicitly.
    """
    overrides = _overrides_for(agent, flow)

    generation_config: dict = {
        "temperature": DEFAULT_TEMPERATURE_BY_AGENT[agent],
        "top_p": DEFAULT_TOP_P,
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        **JSON_GENERATION_CONFIG,
    }
    if overrides is not None and overrides.temperature is not None:
        generation_config["temperature"] = overrides.temperature

    model_tier = DEFAULT_MODEL_TIER_BY_AGENT[agent]
    if overrides is not None and overrides.effort is not None:
        model_tier = EFFORT_TO_MODEL_TIER[overrides.effort]

    return LLMConfig(
        model_tier=model_tier,
        language_model_name=overrides.model if overrides is not None else None,
        generation_config=generation_config,
    )


def _overrides_for(agent: ConversationFlowAgent, flow: FlowConfig) -> AgentModelConfig | None:
    """The flow's overrides for one agent, or ``None`` when it has none."""
    if flow.models is None:
        return None
    return getattr(flow.models, agent)
