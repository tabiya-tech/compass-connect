"""
The driver the deterministic evaluations share: a scripted jobseeker, a whole interview run through
the real orchestrator, and a small snapshot helper.

These evaluations are not unit tests of a stage. They answer a different question: given a flow spec
and a jobseeker who behaves in a certain way, what conversation does the harness actually hold? That
makes them the safety net for spec changes, which product makes in YAML without touching code.

Nothing here calls a model or a service. The Extractor is scripted (the jobseeker decides what the
Extractor would have read from their own answer), the Interviewer's LLM is a fake, and the skill
linker answers from the titles it is given. Every run is therefore deterministic and runs in CI.
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.agent.agent_types import AgentInput, AgentOutput
from app.application_state import StateUpdate
from app.conversation_flows._test_agent_doubles import (
    FakeSkillLinker,
    InterviewerLLMFactory,
    ScriptedExtractor,
    a_conversation_context,
)
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.orchestrator import ConversationFlowOrchestrator
from app.conversation_flows.skills import link_pending_experiences
from app.conversation_flows.stages._test_fixtures import added, fake_extraction
from app.conversation_flows.stages.interviewer import LLMInterviewer
from app.conversation_flows.stages.planner import YamlFlowPlanner
from app.conversation_flows.state import (
    AddResponsibilitiesCall,
    ExtractionResult,
    ConversationFlowState,
    TurnTrace,
    NextDirective,
    UpdateExperienceCall,
)
from app.conversation_memory.conversation_memory_types import ConversationTurn
from app.countries import Country
from app.server_dependencies.database_collections import Collections
from app.store._utils import apply_state_update_to_dict

SESSION_ID = 1

MAX_TURNS = 80
"""A safety net: the bundled flows allow 30 questions, so an interview that passes this is looping."""

SNAPSHOTS_DIR = Path(__file__).parent / "eval_snapshots"
"""Where the directive traces are kept. One JSON file per snapshot, committed and reviewed."""

UPDATE_SNAPSHOTS_ENV_VAR = "UPDATE_EVAL_SNAPSHOTS"
"""Set to ``1`` to rewrite the snapshots instead of comparing against them."""

STOP_MESSAGE = "I would like to stop here, thank you."
NOTHING_MESSAGE = "No, nothing like that."


# ==============================================================================
# The scripted jobseeker
# ==============================================================================

@dataclass(frozen=True)
class ReportedExperience:
    """One piece of work a scripted jobseeker will report when the right topic is asked."""
    title: str
    experience_type: str
    tasks: tuple[str, ...] = ()
    """What they say when asked a depth question about it, one task per question, in order."""
    reveals_type: str | None = None
    """
    What they admit when asked to clarify the type.

    Set ``experience_type`` to ``UNKNOWN`` and this to the real type to script a jobseeker whose first
    answer is too vague to classify.
    """


@dataclass
class ScriptedJobseeker:
    """
    A jobseeker who answers whatever the harness asks, the same way every time.

    They are written against the flow's *topics*, not against a fixed list of turns, so the same
    jobseeker can be run through a changed spec or through another flow and still make sense. That is
    what the spec-swap and multi-flow evaluations need.
    """
    id: str
    by_topic: dict[str, list[ReportedExperience]] = field(default_factory=dict)
    """Topic ID -> the work they report when that topic is asked. A topic that is missing gets nothing."""
    stops_after_questions: int | None = None
    """When set, they ask to stop once they have answered this many questions."""

    answered: int = field(default=0, init=False)
    reported: set[str] = field(default_factory=set, init=False)
    depth_answers: dict[str, int] = field(default_factory=dict, init=False)

    def answer(self, directive: NextDirective, *, target_title: str | None) -> tuple[str, ExtractionResult]:
        """
        What they say to ``directive``, and what the Extractor would have read from it.

        :param directive: The move the question they are answering came from.
        :param target_title: The title of the experience the question is about, when it is about one.
        """
        self.answered += 1
        if self.stops_after_questions is not None and self.answered > self.stops_after_questions:
            return STOP_MESSAGE, fake_extraction(intent="USER_REQUESTED_STOP")

        if directive.action == "ASK_TOPIC":
            return self._report(self._unreported_under(directive.target.id if directive.target else None))
        if directive.action == "ASK_TOPIC_FOLLOW_UP":
            # The follow-up asks for anything else under the same topic, and they said it all at once.
            return self._report([])
        if directive.action == "ASK_BREADTH":
            return self._report(self._unreported_anywhere())
        if directive.action == "CLARIFY_TYPE":
            return self._clarify(directive, target_title)
        if directive.action == "ASK_DEPTH":
            return self._one_more_task(directive, target_title)
        raise AssertionError(f"the scripted jobseeker was asked a {directive.action}, which it cannot answer")

    # ----- one answer per kind of question -----

    def _unreported_under(self, topic_id: str | None) -> list["ReportedExperience"]:
        return [experience for experience in self.by_topic.get(topic_id or "", [])
                if experience.title not in self.reported]

    def _unreported_anywhere(self) -> list["ReportedExperience"]:
        """
        The next single piece of work they have not mentioned yet.

        A breadth question asks about one thing ("What is the main work you do right now?"), unlike a
        topic question, which asks for everything of one kind at once.
        """
        return [experience for experience in self._all() if experience.title not in self.reported][:1]

    def _report(self, experiences: list["ReportedExperience"]) -> tuple[str, ExtractionResult]:
        if not experiences:
            return NOTHING_MESSAGE, fake_extraction(intent="NO_MORE_INFO")
        for experience in experiences:
            self.reported.add(experience.title)
        message = " ".join(f"I did this: {experience.title}." for experience in experiences)
        return message, fake_extraction(*(added(experience.title, experience.experience_type)
                                          for experience in experiences))

    def _clarify(self, directive: NextDirective, target_title: str | None) -> tuple[str, ExtractionResult]:
        experience = self._by_title(target_title)
        revealed = experience.reveals_type if experience and experience.reveals_type else "UNSEEN_UNPAID"
        return ("It was not paid, it was my family's.",
                fake_extraction(UpdateExperienceCall(experience_id=directive.target_experience_id or "",
                                                     experience_type=revealed)))

    def _one_more_task(self, directive: NextDirective, target_title: str | None) -> tuple[str, ExtractionResult]:
        experience_id = directive.target_experience_id or ""
        already_answered = self.depth_answers.get(experience_id, 0)
        self.depth_answers[experience_id] = already_answered + 1
        task = self._task_of(target_title, already_answered)
        return task, fake_extraction(AddResponsibilitiesCall(experience_id=experience_id, responsibilities=[task]))

    def _task_of(self, target_title: str | None, index: int) -> str:
        """Their next task for that experience, or a generic one once they have run out of scripted ones."""
        experience = self._by_title(target_title)
        if experience is not None and index < len(experience.tasks):
            return experience.tasks[index]
        return f"I did another part of {target_title or 'that work'}, number {index + 1}"

    def _by_title(self, title: str | None) -> "ReportedExperience | None":
        return next((experience for experience in self._all() if experience.title == title), None)

    def _all(self) -> list["ReportedExperience"]:
        return [experience for experiences in self.by_topic.values() for experience in experiences]


# ==============================================================================
# The interview
# ==============================================================================

@dataclass(frozen=True)
class TraceRow:
    """One turn of a conversation, as the evaluations compare it."""
    turn: int
    action: str
    reason: str
    target: str | None
    phase: str
    questions_used: int

    def as_dict(self) -> dict[str, Any]:
        """The row as the snapshot stores it."""
        return {"turn": self.turn, "action": self.action, "reason": self.reason,
                "target": self.target, "phase": self.phase, "questions_used": self.questions_used}


class ScriptedInterview:  # pylint: disable=too-many-instance-attributes  # a driver: it holds a whole interview
    """
    A whole interview, from the opener to the closing message, with the real orchestrator in the middle.

    Everything the harness owns runs for real: Stage 3, the planner, the Interviewer's prompt building,
    the guardrails, the circuit breaker, the skill linking and Stage 7. Only the two LLM calls and the
    linker's network call are doubles.
    """

    def __init__(self, bundle: FlowBundle, jobseeker: ScriptedJobseeker) -> None:
        self.bundle = bundle
        self.jobseeker = jobseeker
        self.state = ConversationFlowState.new(SESSION_ID, bundle)
        self.linker = FakeSkillLinker()
        self.messages: list[str] = []
        self.user_messages: list[str] = []
        self.traces: list[TurnTrace] = []
        self.trace: list[TraceRow] = []
        self._extractor = ScriptedExtractor()
        self._turns: list[ConversationTurn] = []
        self._orchestrator = ConversationFlowOrchestrator(
            bundle=bundle,
            extractor=self._extractor,
            interviewer=LLMInterviewer(bundle, llm_factory=InterviewerLLMFactory()),
            planner=YamlFlowPlanner(bundle),
            skill_linker=self.linker,
            country_of_user=Country.KENYA,
        )

    async def run(self) -> "ScriptedInterview":
        """Open the interview and answer every question until it closes. Returns itself, so it chains."""
        await self._turn(AgentInput(message="", is_artificial=True))
        for _ in range(MAX_TURNS):
            if self.state.finished:
                await self._link_pending_in_background()
                return self
            directive = self.traces[-1].directive
            message, extraction = self.jobseeker.answer(directive, target_title=self._title_of(directive))
            self._extractor.next_result = extraction
            self.user_messages.append(message)
            await self._turn(AgentInput(message=message))
        raise AssertionError(f"the interview of '{self.jobseeker.id}' did not close within {MAX_TURNS} turns")

    async def _link_pending_in_background(self) -> None:
        """Simulate the frontend calling ``POST /experiences/link-skills`` for any pending experiences."""
        if not self.state.pending_skill_experience_ids:
            return

        async def _apply_updates(_session_id: int, updates: list[StateUpdate]) -> list[bool]:
            doc = self.state.to_document()
            results = [
                apply_state_update_to_dict(doc, update)
                if update.collection == Collections.CONVERSATION_FLOW_STATE
                else False
                for update in updates
            ]
            self.state = ConversationFlowState.from_document(doc)
            return results

        await link_pending_experiences(
            self.state,
            update_state=_apply_updates,
            skill_linker=self.linker,
            country_of_user=Country.KENYA,
        )

    @property
    def actions(self) -> list[str]:
        """The action of every turn, which is the shape of the conversation."""
        return [row.action for row in self.trace]

    def snapshot_payload(self) -> dict[str, Any]:
        """Everything a reviewer needs to see when a planner or spec change moves a conversation."""
        return {
            "jobseeker": self.jobseeker.id,
            "flow": self.bundle.flow.config.id,
            "turns": [row.as_dict() for row in self.trace],
            "outcome": {
                "finished": self.state.finished,
                "finish_reason": self.state.finish_reason,
                "questions_used": self.state.turn_tracking.questions_used,
                "max_questions": self.state.turn_tracking.max_questions,
                "topic_status": {topic_id: coverage.status
                                 for topic_id, coverage in self.state.topic_coverage.items()},
                "experiences": [{"title": experience.title,
                                 "experience_type": experience.experience_type,
                                 "responsibilities": list(experience.responsibilities),
                                 "status": experience.status,
                                 "skills_linked": experience.skills_linked}
                                for experience in self.state.experiences],
            },
        }

    def _title_of(self, directive: NextDirective) -> str | None:
        experience = self.state.find_experience(directive.target_experience_id or "")
        return experience.title if experience is not None else None

    async def _turn(self, user_input: AgentInput) -> None:
        message, trace = await self._orchestrator.run_turn(state=self.state,
                                                           user_input=user_input,
                                                           context=a_conversation_context(self._turns))
        self.messages.append(message)
        self.traces.append(trace)
        self.trace.append(TraceRow(turn=len(self.trace),
                                   action=trace.directive.action,
                                   reason=trace.directive.reason,
                                   target=trace.directive.target.id if trace.directive.target else None,
                                   phase=trace.directive.phase,
                                   questions_used=self.state.turn_tracking.questions_used))
        self._turns.append(ConversationTurn(
            index=len(self._turns),
            input=user_input,
            output=AgentOutput(message_for_user=message, finished=self.state.finished,
                               agent_response_time_in_sec=0, llm_stats=[])))


# ==============================================================================
# Snapshots
# ==============================================================================

def assert_matches_snapshot(name: str, payload: dict[str, Any]) -> None:
    """
    Compare ``payload`` against the committed snapshot ``name``, or rewrite it when asked to.

    A planner or spec change that moves a conversation shows up here as a diff in the pull request,
    which is the point: the change is reviewed as a conversation, not as a line of Python. Rewrite the
    snapshots with ``UPDATE_EVAL_SNAPSHOTS=1 poetry run pytest app/conversation_flows``, then read the
    diff before committing it.
    """
    path = SNAPSHOTS_DIR / f"{name}.json"

    if os.getenv(UPDATE_SNAPSHOTS_ENV_VAR) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return

    assert path.is_file(), (
        f"there is no snapshot for '{name}'. Create it with "
        f"{UPDATE_SNAPSHOTS_ENV_VAR}=1 poetry run pytest app/conversation_flows, then review {path}.")
    assert json.loads(path.read_text(encoding="utf-8")) == payload, (
        f"the conversation no longer matches the snapshot '{name}'. If the change is intended, rewrite it with "
        f"{UPDATE_SNAPSHOTS_ENV_VAR}=1 poetry run pytest app/conversation_flows and review the diff.")
