"""
Stage 2: :class:`LLMExtractor`.

One LLM call per turn that reads the person's latest answer and turns it into tool calls for Stage 3.
It never writes anything the person sees.

The output schema is narrowed to the pinned specs at construction time: ``experience_type`` can only be
a type the experience types spec declares (or ``UNKNOWN``) and ``topic`` can only be a topic the flow
declares. A type or a topic that does not exist is therefore rejected by the provider or by Pydantic,
rather than reaching Stage 3 as a bad tool call.

When the call fails, the turn is not lost: the Extractor returns an empty, flagged result and the
orchestrator (PR 4) carries on with the planner, which still sees the person's message.
"""
import logging
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, create_model

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import UNKNOWN_EXPERIENCE_TYPE
from app.conversation_flows.llm.model_resolution import resolve_llm_config
from app.conversation_flows.llm.structured_call import LLMFactory, call_structured
from app.conversation_flows.stages.prompts import cached_by_bundle, extractor_prompt
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    ExtractionIntent,
    ExtractionResult,
    ConversationFlowState,
    MarkTopicCoveredCall,
    UpdateExperienceCall,
)
from common_libs.llm.factory import get_llm

ERROR_TURN_RESULT = ExtractionResult(reasoning="", intent="VAGUE_OR_OFF_TOPIC", tool_calls=[], is_error_turn=True)
"""What a failed extraction returns. Nothing is recorded, and the orchestrator counts the error turn."""


class _ExtractorOutput(BaseModel):
    """
    Base of the narrowed output model. The fields are added per bundle, see :func:`build_output_model`.

    Unknown keys are rejected, so a model that invents a field fails the parse and is retried instead of
    having the extra silently dropped.
    """
    model_config = ConfigDict(extra="forbid")


@cached_by_bundle
def build_output_model(bundle: FlowBundle) -> type[_ExtractorOutput]:
    """
    The output schema for one pinned bundle, with its types and topics baked into it.

    ``reasoning`` comes first so the model settles what is new before it emits any call (spec 6.2).

    :param bundle: The pinned specs the session runs with.
    :return: A Pydantic model the provider can be asked to answer with.
    """
    types_config = bundle.experience_types.config
    experience_type = Literal[tuple([*types_config.type_ids, UNKNOWN_EXPERIENCE_TYPE])]  # type: ignore[valid-type]

    tool_calls: list[type[BaseModel]] = [
        _narrow_call(AddExperienceCall,
                     experience_type=(experience_type, Field(description="The type of work this experience is."))),
        _narrow_call(UpdateExperienceCall,
                     experience_type=(Optional[experience_type],
                                      Field(default=None, description="The corrected type, if any."))),
        _narrow_call(AddResponsibilitiesCall),
    ]
    topic_ids = bundle.flow.config.topic_ids
    if topic_ids:
        # A flow with no topics (a pure breadth flow) has nothing to mark covered, so the tool is left out
        # rather than offered with an empty set of valid values.
        tool_calls.append(_narrow_call(
            MarkTopicCoveredCall,
            topic=(Literal[tuple(topic_ids)],  # type: ignore[valid-type]
                   Field(description="The id of the topic the person said has nothing (more) in it.")),
        ))

    tool_call = Annotated[Union[tuple(tool_calls)], Field(discriminator="tool")]  # type: ignore[valid-type]

    return create_model(
        "ExtractorOutput",
        __base__=_ExtractorOutput,
        reasoning=(str, Field(description="What the latest answer says, which recorded experiences it "
                                          "refers to, and what in it is new. Write this first.")),
        intent=(ExtractionIntent,
                Field(description="How the latest answer relates to the question that was asked.")),
        tool_calls=(list[tool_call],  # type: ignore[valid-type]
                    Field(default_factory=list,
                          description="What to record from the latest answer. Empty when it records nothing.")),
    )


def _narrow_call(call_model: type[BaseModel], **fields) -> type[BaseModel]:
    """
    ``call_model`` as the provider is asked for it: ``fields`` overridden, and ``tool`` made required.

    The tool call models give ``tool`` a default so code can build them without naming it, but that
    default leaves it out of the schema's required fields. The union of calls is told apart by ``tool``,
    so a call without it cannot be parsed: the provider must be told it always has to send it.
    """
    tool_name = call_model.model_fields["tool"].default
    return create_model(
        f"Narrowed{call_model.__name__}",
        __base__=call_model,
        tool=(Literal[tool_name], Field(description=f'Always "{tool_name}".')),
        **fields,
    )


class LLMExtractor:
    """
    A :class:`~app.conversation_flows.protocols.Extractor` driven entirely by a pinned flow bundle.

    One instance can serve every session that pinned the same specs: it holds no per-session state, and
    its prompt and schema depend only on the bundle.
    """

    def __init__(self,
                 bundle: FlowBundle,
                 *,
                 llm_factory: LLMFactory = get_llm,
                 logger: logging.Logger | None = None) -> None:
        """
        :param bundle: The pinned specs. The prompt and the output schema are built from it, once.
        :param llm_factory: Builds the LLM. Tests pass a stub so no call leaves the process.
        :param logger: Where attempts and failures are logged.
        """
        self._bundle = bundle
        self._llm_factory = llm_factory
        self._logger = logger or logging.getLogger(__name__)
        self._output_model = build_output_model(bundle)
        self._system_prompt = extractor_prompt.build_system_prompt(bundle)
        self._llm_config = resolve_llm_config("extractor", bundle.flow.config)

    @property
    def output_model(self) -> type[BaseModel]:
        """The narrowed schema this Extractor asks the model to answer with. Read by tests and traces."""
        return self._output_model

    @property
    def system_prompt(self) -> str:
        """The session-static system prompt. It is the same on every turn, which keeps it cacheable."""
        return self._system_prompt

    async def extract(self,
                      *,
                      state: ConversationFlowState,
                      transcript: list[tuple[str, str]],
                      user_message: str) -> tuple[ExtractionResult, list[LLMStats]]:
        """
        Read ``user_message`` and return what it says as tool calls.

        :param state: The state before this turn, which the prompt renders as the ledger.
        :param transcript: The conversation so far, including the pair this ``user_message`` closes.
        :param user_message: The answer to extract from.
        :return: What was read, and the stats of the call. A failed call returns
            :data:`ERROR_TURN_RESULT` rather than raising.
        """
        output, stats = await call_structured(
            llm_factory=self._llm_factory,
            llm_config=self._llm_config,
            system_prompt=self._system_prompt,
            user_message=extractor_prompt.build_user_message(state=state,
                                                             conversation=transcript,
                                                             user_message=user_message),
            output_model=self._output_model,
            logger=self._logger,
        )
        if output is None:
            self._logger.warning("The Extractor could not read the answer. Recording nothing for this turn.")
            return ERROR_TURN_RESULT.model_copy(deep=True), stats

        return ExtractionResult.model_validate(output.model_dump()), stats
