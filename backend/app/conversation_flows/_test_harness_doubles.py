"""
Doubles the PR 4 tests share: a skill linker, an Extractor and an Interviewer LLM that never leave the
process, and the small builders the orchestrator, skills and projection tests all need.

Nothing here calls a model or a service, so every test that uses these runs offline and deterministically.
"""
import asyncio
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from app.agent.agent_types import AgentInput, AgentOutput, LLMStats
from app.agent.experience.timeline import Timeline
from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.linker import ISkillLinker, SkillLinkerResponse
from app.conversation_flows.linked_skills_repository import ILinkedSkillsRepository, LinkedSkills
from app.conversation_flows.protocols import Transcript
from app.conversation_flows.state import ExtractionResult, HarnessSessionState, InterviewerOutput
from app.conversation_memory.conversation_memory_types import (
    ConversationContext,
    ConversationHistory,
    ConversationTurn,
)
from app.countries import Country
from app.vector_search.esco_entities import SkillEntity
from common_libs.llm.models_utils import LLM, LLMConfig, LLMInput, LLMResponse

FAKE_PROMPT_TOKENS = 100
FAKE_RESPONSE_TOKENS = 20


def a_skill(preferred_label: str) -> SkillEntity:
    """One taxonomy skill, with only the fields a test reads filled in meaningfully."""
    return SkillEntity(id=f"id-{preferred_label}",
                       UUID=f"uuid-{preferred_label}",
                       preferredLabel=preferred_label,
                       altLabels=[],
                       description="",
                       score=1.0,
                       skillType="skill/competence")


class LinkerCall(BaseModel):
    """What :class:`FakeSkillLinker` was asked, so a test can assert on it without a mock library."""
    model_config = {"arbitrary_types_allowed": True}

    experience_title: str
    responsibilities: list[str]
    work_type: WorkType | None
    country_of_interest: Country
    questions_and_answers: list[tuple[str, str]]
    company_name: str | None
    location: str | None
    timeline: Timeline | None


class FakeSkillLinker(ISkillLinker):
    """
    A linker that answers from the titles it is given, and can be made slow or made to fail.

    Being slow on purpose is what lets a test tell a parallel ``gather`` from a sequential loop: with
    ``hold``, every call has to be in flight before any of them can finish.
    """

    def __init__(self, *,
                 fails_for: tuple[str, ...] = (),
                 hold: asyncio.Event | None = None,
                 expected_calls: int = 0) -> None:
        """
        :param fails_for: Experience titles the linker raises for.
        :param hold: When set, no call returns until every one of ``expected_calls`` has started.
        :param expected_calls: How many calls ``hold`` waits for.
        """
        self.calls: list[LinkerCall] = []
        self._fails_for = fails_for
        self._hold = hold
        self._expected_calls = expected_calls
        self.max_in_flight = 0
        self._in_flight = 0

    async def execute(self, *,  # pylint: disable=too-many-arguments  # it implements ISkillLinker
                      experience_title: str,
                      responsibilities: list[str],
                      company_name: str | None = None,
                      country_of_interest: Country = Country.UNSPECIFIED,
                      work_type: WorkType | None = None,
                      location: str | None = None,
                      timeline: Timeline | None = None,
                      questions_and_answers: list[tuple[str, str]] | None = None) -> SkillLinkerResponse:
        self.calls.append(LinkerCall(experience_title=experience_title,
                                     responsibilities=list(responsibilities),
                                     work_type=work_type,
                                     country_of_interest=country_of_interest,
                                     questions_and_answers=list(questions_and_answers or []),
                                     company_name=company_name,
                                     location=location,
                                     timeline=timeline))
        self._in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self._in_flight)
        try:
            if self._hold is not None:
                if len(self.calls) >= self._expected_calls:
                    self._hold.set()
                await asyncio.wait_for(self._hold.wait(), timeout=5)
            if experience_title in self._fails_for:
                raise RuntimeError(f"the linker is down for '{experience_title}'")
            return SkillLinkerResponse(
                top_skills=[a_skill(f"top skill of {experience_title}")],
                remaining_skills=[a_skill(f"other skill of {experience_title}")],
                title_candidates=[f"Normalized {experience_title}", "A second candidate"],
                llm_stats=[LLMStats(prompt_token_count=FAKE_PROMPT_TOKENS,
                                    response_token_count=FAKE_RESPONSE_TOKENS,
                                    response_time_in_sec=0.1)],
            )
        finally:
            self._in_flight -= 1


class FakeLinkedSkillsRepository(ILinkedSkillsRepository):
    """An in-memory :class:`ILinkedSkillsRepository` that claims the way the database one does."""

    def __init__(self, rows: list[LinkedSkills] | None = None) -> None:
        self.rows: dict[tuple[int, str], LinkedSkills] = {
            (row.session_id, row.experience_id): row for row in rows or []}

    async def claim(self, session_id: int, experience_id: str, *, started_at: datetime,
                    stale_before: datetime) -> bool:
        existing = self.rows.get((session_id, experience_id))
        if existing is not None and (existing.status == "done" or existing.started_at >= stale_before):
            return False
        self.rows[(session_id, experience_id)] = LinkedSkills(session_id=session_id, experience_id=experience_id,
                                                              status="linking", started_at=started_at)
        return True

    async def save_linked(self, linked: LinkedSkills) -> bool:
        if not self._holds_claim(linked.session_id, linked.experience_id, linked.started_at):
            return False
        self.rows[(linked.session_id, linked.experience_id)] = linked
        return True

    async def release(self, session_id: int, experience_id: str, *, started_at: datetime) -> None:
        if self._holds_claim(session_id, experience_id, started_at):
            del self.rows[(session_id, experience_id)]

    def _holds_claim(self, session_id: int, experience_id: str, started_at: datetime) -> bool:
        existing = self.rows.get((session_id, experience_id))
        return existing is not None and existing.status == "linking" and existing.started_at == started_at

    async def find_linked(self, session_id: int) -> list[LinkedSkills]:
        return [row for (row_session_id, _), row in self.rows.items()
                if row_session_id == session_id and row.status == "done"]

    async def delete(self, session_id: int, experience_ids: list[str]) -> None:
        for experience_id in experience_ids:
            self.rows.pop((session_id, experience_id), None)

    async def delete_session(self, session_id: int) -> None:
        self.rows = {key: row for key, row in self.rows.items() if key[0] != session_id}


class ScriptedExtractor:
    """
    An :class:`~app.conversation_flows.protocols.Extractor` that returns what the test lines up next.

    The test sets :attr:`next_result` before each turn, which keeps a scripted conversation readable:
    the answer and what the Extractor made of it sit next to each other.
    """

    def __init__(self, next_result: ExtractionResult | None = None) -> None:
        self.next_result = next_result
        self.user_messages: list[str] = []
        self.transcripts: list[Transcript] = []

    async def extract(self, *,
                      state: HarnessSessionState,  # pylint: disable=unused-argument  # it implements Extractor
                      transcript: Transcript,
                      user_message: str) -> tuple[ExtractionResult, list[LLMStats]]:
        """What the test lined up, plus the stats of the call it stands in for."""
        assert self.next_result is not None, "the test did not line up what the Extractor reads this turn"
        self.user_messages.append(user_message)
        self.transcripts.append(list(transcript))
        return self.next_result, [LLMStats(prompt_token_count=FAKE_PROMPT_TOKENS,
                                           response_token_count=FAKE_RESPONSE_TOKENS,
                                           response_time_in_sec=0.1)]


class InterviewerLLM(LLM):
    """One LLM handed out by :class:`InterviewerLLMFactory`."""

    def __init__(self, factory: "InterviewerLLMFactory") -> None:
        self._factory = factory

    async def generate_content(self, llm_input: LLMInput | str,
                               response_schema: type[BaseModel] | None = None) -> LLMResponse:
        return LLMResponse(text=self._factory.next_answer(),
                           prompt_token_count=FAKE_PROMPT_TOKENS,
                           response_token_count=FAKE_RESPONSE_TOKENS)


DISTINCT_QUESTIONS: tuple[str, ...] = (
    "What did you do to get that work started?",
    "Who were the people you served there?",
    "How did you keep your tools and your place in order?",
    "What happened with the money side of it?",
    "Tell me about the busiest part of a day there.",
    "What went wrong sometimes, and what did you do about it?",
    "How did you carry or move the things you worked with?",
    "What did you write down or keep track of?",
    "What did you get ready before you opened?",
    "What did you do at the end of a day there?",
)
"""
Questions that differ from one another in more than a word.

The real Stage 6 rejects a near-verbatim repeat, so a fake Interviewer that answers with the same
sentence and a changing number would send every scripted conversation down the fallback path instead
of the one under test.
"""


class InterviewerLLMFactory:
    """
    Stands in for :func:`common_libs.llm.factory.get_llm` when the real Interviewer is under test.

    By default every call answers with a question from :data:`DISTINCT_QUESTIONS`, so the real Stage 6
    repeat check lets a scripted conversation run to its end. A test that is about a rejected draft
    passes its own ``answer``.
    """

    def __init__(self, answer: Callable[[int], str] | None = None) -> None:
        """
        :param answer: Given the number of the call (1, 2, ...), the raw text the model answers with.
        """
        self.call_count = 0
        self._answer = answer or (lambda call: InterviewerOutput(
            message=DISTINCT_QUESTIONS[(call - 1) % len(DISTINCT_QUESTIONS)]).model_dump_json())

    def __call__(self, *,
                 system_instructions: list[str] | str | None = None,
                 config: LLMConfig = LLMConfig()) -> InterviewerLLM:
        return InterviewerLLM(self)

    def next_answer(self) -> str:
        """The answer for the next call."""
        self.call_count += 1
        return self._answer(self.call_count)


def a_conversation_context(turns: list[ConversationTurn]) -> ConversationContext:
    """A context holding ``turns`` as the full history, which is what Stage 1 reads."""
    history = ConversationHistory(turns=list(turns))
    return ConversationContext(all_history=history, history=history)


def a_turn(index: int, *, user_message: str, is_artificial: bool, assistant_message: str) -> ConversationTurn:
    """One recorded turn of a conversation: what the person said and what Compass answered."""
    return ConversationTurn(
        index=index,
        input=AgentInput(message=user_message, is_artificial=is_artificial),
        output=AgentOutput(message_for_user=assistant_message,
                           finished=False,
                           agent_response_time_in_sec=0,
                           llm_stats=[]),
    )
