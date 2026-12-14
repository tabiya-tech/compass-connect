"""
Stage 5: :class:`LLMInterviewer`.

It phrases the single move Stage 4 chose, and nothing else. It does not decide what comes next, it does
not record anything, and it never sees the sequencing rules.

A move whose ``ask_mode`` is ``fixed`` carries its wording straight from the YAML, so it is returned
verbatim with **no LLM call at all** (spec section 6.3). Only ``adapted`` moves reach the model.

When the call fails, an empty message is returned on purpose: Stage 6 flags it as empty and the
orchestrator (PR 4) falls back to the phase fallback, which is deterministic.
"""
import logging

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.llm.model_resolution import resolve_llm_config
from app.conversation_flows.llm.structured_call import LLMFactory, call_structured
from app.conversation_flows.stages.prompts import interviewer_prompt
from app.conversation_flows.state import HarnessSessionState, InterviewerOutput, NextDirective
from common_libs.llm.factory import get_llm

EMPTY_OUTPUT = InterviewerOutput(reasoning="", message="")
"""What a failed call returns. Stage 6 rejects it as empty and the orchestrator falls back."""


class LLMInterviewer:
    """
    An :class:`~app.conversation_flows.protocols.Interviewer` driven entirely by a pinned flow bundle.

    One instance can serve every session that pinned the same specs: it holds no per-session state, and
    its prompt depends only on the bundle.
    """

    def __init__(self,
                 bundle: FlowBundle,
                 *,
                 llm_factory: LLMFactory = get_llm,
                 logger: logging.Logger | None = None) -> None:
        """
        :param bundle: The pinned specs. The prompt is built from it, once.
        :param llm_factory: Builds the LLM. Tests pass a stub so no call leaves the process.
        :param logger: Where attempts and failures are logged.
        """
        self._bundle = bundle
        self._llm_factory = llm_factory
        self._logger = logger or logging.getLogger(__name__)
        self._system_prompt = interviewer_prompt.build_system_prompt(bundle)
        self._llm_config = resolve_llm_config("interviewer", bundle.flow.config)

    @property
    def system_prompt(self) -> str:
        """The session-static system prompt. It is the same on every turn, which keeps it cacheable."""
        return self._system_prompt

    async def compose(self,
                      *,
                      state: HarnessSessionState,
                      directive: NextDirective,
                      transcript: list[tuple[str, str]],
                      retry_feedback: str | None = None) -> tuple[InterviewerOutput, list[LLMStats]]:
        """
        Phrase ``directive`` as the message the person will read.

        :param state: The current state, read for the target experience and the questions already asked.
        :param directive: The one move to phrase.
        :param transcript: The conversation so far, oldest first.
        :param retry_feedback: Why Stage 6 rejected the previous attempt, when this is a retry.
        :return: The message, and the stats of each attempt. A fixed move returns no stats, because it
            never reaches the model; a failed call returns the stats of the attempts it made.
        """
        if directive.ask_mode == "fixed":
            return self._fixed_message(directive), []

        output, stats = await call_structured(
            llm_factory=self._llm_factory,
            llm_config=self._llm_config,
            system_prompt=self._system_prompt,
            user_message=interviewer_prompt.build_user_message(state=state,
                                                               directive=directive,
                                                               conversation=transcript,
                                                               retry_feedback=retry_feedback),
            output_model=InterviewerOutput,
            logger=self._logger,
        )
        if output is None:
            self._logger.warning("The Interviewer could not phrase a %s move. Falling back.", directive.action)
            return EMPTY_OUTPUT.model_copy(deep=True), stats

        return output, stats

    @staticmethod
    def _fixed_message(directive: NextDirective) -> InterviewerOutput:
        """
        The YAML wording of a fixed move, verbatim.

        A fixed move without any canonical text is a flow that cannot phrase itself; the empty message
        it produces is caught by Stage 6, the same way a failed call is.
        """
        return InterviewerOutput(
            reasoning="",
            message=directive.base_text or "",
            target_experience_id=directive.target_experience_id,
        )
