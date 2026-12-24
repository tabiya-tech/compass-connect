"""
The interfaces the orchestrator depends on. Each stage implementation (planner, extractor, interviewer)
satisfies one of these, so it can be swapped or faked in tests without touching the orchestrator.
"""
from typing import Protocol

from app.agent.agent_types import LLMStats
from app.conversation_flows.state import (
    ExtractionResult,
    ConversationFlowState,
    InterviewerOutput,
    NextDirective,
    PlanResult,
)

Transcript = list[tuple[str, str]]
"""The conversation so far as ``(assistant_message, user_message)`` pairs, oldest first."""


class FlowPlanner(Protocol):
    """Stage 4: decides the next move. Pure Python, no I/O and no LLM calls."""

    def plan_opener(self, state: ConversationFlowState) -> NextDirective:
        """The first move of the session (turn 0). Does not use the question budget."""

    def plan_turn(self,
                  *,
                  state_before: ConversationFlowState,
                  state_after: ConversationFlowState,
                  extraction: ExtractionResult,
                  user_message: str) -> PlanResult:
        """The next move after a user message. ``state_after`` is the state Stage 3 recorded into, and is updated in place."""


class Extractor(Protocol):
    """Stage 2: reads the latest user message and turns it into tool calls."""

    async def extract(self,
                      *,
                      state: ConversationFlowState,
                      transcript: Transcript,
                      user_message: str) -> tuple[ExtractionResult, list[LLMStats]]:
        """Extract from ``user_message`` only. ``transcript`` gives the context it answers."""


class Interviewer(Protocol):
    """Stage 5: phrases the directive Stage 4 chose."""

    async def compose(self,
                      *,
                      state: ConversationFlowState,
                      directive: NextDirective,
                      transcript: Transcript,
                      retry_feedback: str | None = None) -> tuple[InterviewerOutput | None, list[LLMStats]]:
        """
        Phrase ``directive``. ``retry_feedback`` explains why Stage 6 rejected the previous attempt.

        Returns ``None`` instead of an output when the call failed outright, so the orchestrator can tell
        an outage, which it should not call again, from an empty draft, which a retry may fix.
        """


class SemanticGuardrails(Protocol):
    """Stage 6, second pass: the checks on the Interviewer's draft that need to understand it."""

    async def check(self,
                    *,
                    state: ConversationFlowState,
                    directive: NextDirective,
                    transcript: Transcript,
                    draft: str) -> tuple[list[str], list[LLMStats]]:
        """
        The rules ``draft`` breaks, as violation names, and the stats of the calls.

        Never raises. When the check cannot run, it finds no violation, so the draft keeps the deterministic verdict.
        """
