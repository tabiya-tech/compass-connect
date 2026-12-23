"""
Test doubles the Stage 2 and Stage 5 tests share: a fake LLM that never leaves the process, and
builders for a flow bundle with one spec field changed.

An overridden bundle is re-hashed from the config it carries, the way the loader hashes the file it
read. Without that, two bundles that differ would share a prompt-cache entry, and a test that changes a
spec would silently assert against the prompt of the unchanged one.
"""
import asyncio
import hashlib
import os
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.conversation_flows.config.loader import FlowBundle, LoadedSpec, clear_spec_cache, load_flow_bundle
from app.conversation_flows.config.schemas import FlowConfig, RegionContextConfig
from app.conversation_flows.state import (
    CurrentTarget,
    HarnessExperience,
    HarnessSessionState,
    NextDirective,
)
from common_libs.llm.decision_models import (
    ChoiceQuestion,
    DecisionAnswer,
    DecisionLLM,
    DecisionLLMConfig,
    DecisionResponse,
    YesNoQuestion,
)
from common_libs.llm.models_utils import LLM, LLMConfig, LLMInput, LLMResponse

LITE_FLOW_ID = "compass_lite"
REGION_CONTEXT_ID = "kenya_en"

FAKE_PROMPT_TOKENS = 100
FAKE_RESPONSE_TOKENS = 20


def load_bundle(flow_id: str = LITE_FLOW_ID, region_context_id: str = REGION_CONTEXT_ID) -> FlowBundle:
    """The real bundled specs, straight off disk."""
    clear_spec_cache()
    return load_flow_bundle(flow_id, region_context_id)


def with_flow_overrides(bundle: FlowBundle, **overrides: Any) -> FlowBundle:
    """``bundle`` with top-level ``FlowConfig`` fields replaced, and a hash that reflects the change."""
    config = FlowConfig.model_validate({**bundle.flow.config.model_dump(), **overrides})
    return replace(bundle, flow=_rehashed(config))


def with_region_overrides(bundle: FlowBundle, **overrides: Any) -> FlowBundle:
    """``bundle`` with ``RegionContextConfig`` fields replaced, and a hash that reflects the change."""
    config = RegionContextConfig.model_validate({**bundle.region_context.config.model_dump(), **overrides})
    return replace(bundle, region_context=_rehashed(config))


def _rehashed(config: BaseModel) -> LoadedSpec:
    """A loaded spec whose hash is derived from the config, as the loader derives it from the file."""
    return LoadedSpec(config=config, hash=hashlib.sha256(config.model_dump_json().encode()).hexdigest())


class FakeLLM(LLM):
    """One LLM handed out by :class:`FakeLLMFactory`. It answers from the factory's queue."""

    def __init__(self, factory: "FakeLLMFactory") -> None:
        self._factory = factory

    async def generate_content(self, llm_input: LLMInput | str,
                               response_schema: type[BaseModel] | None = None) -> LLMResponse:
        self._factory.user_messages.append(llm_input if isinstance(llm_input, str) else llm_input.model_dump_json())
        self._factory.response_schemas.append(response_schema)
        answer = self._factory.next_answer()
        if isinstance(answer, Exception):
            raise answer
        return LLMResponse(text=answer,
                           prompt_token_count=FAKE_PROMPT_TOKENS,
                           response_token_count=FAKE_RESPONSE_TOKENS)


class FakeLLMFactory:
    """
    Stands in for :func:`common_libs.llm.factory.get_llm`.

    It hands out the queued answers in order, and records how it was built and what it was asked, so a
    test can assert on the system prompt, the model config and the user message without a network call.
    An answer is a JSON string, a Pydantic model (serialized for you) or an exception to raise.
    """

    def __init__(self, *answers: str | BaseModel | Exception) -> None:
        self.answers: list[str | BaseModel | Exception] = list(answers)
        self.system_instructions: list[str | list[str] | None] = []
        self.configs: list[LLMConfig] = []
        self.user_messages: list[str] = []
        self.response_schemas: list[type[BaseModel] | None] = []

    def __call__(self, *,
                 system_instructions: list[str] | str | None = None,
                 config: LLMConfig = LLMConfig()) -> FakeLLM:
        self.system_instructions.append(system_instructions)
        self.configs.append(config)
        return FakeLLM(self)

    @property
    def call_count(self) -> int:
        """How many times the fake LLM was actually asked to generate something."""
        return len(self.user_messages)

    def next_answer(self) -> str | Exception:
        """The next queued answer. The last one repeats, so a test only queues what it cares about."""
        if not self.answers:
            raise AssertionError("The fake LLM was called more times than the test queued answers for")
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return answer if isinstance(answer, (str, Exception)) else answer.model_dump_json()


Question = YesNoQuestion | ChoiceQuestion
DecisionAnswerer = Callable[[Sequence[Question]], DecisionResponse]
"""Answers a batch of questions, so a test can answer the questions a stage built without knowing them up front."""


def answer_favouring(question: Question, option: str, probability: float) -> DecisionAnswer:
    """An answer to ``question`` that gives ``option`` ``probability`` and shares the rest among the other options."""
    others = [other for other in question.options if other != option]
    return DecisionAnswer(question_id=question.id,
                          probabilities={option: probability, **{other: (1 - probability) / len(others)
                                                                 for other in others}})


def answering(choices: dict[str, tuple[str, float]], *, otherwise: tuple[int, float] = (0, 1.0)) -> DecisionAnswerer:
    """
    Answer each question named in ``choices`` with its ``(option, probability)``, and every other question
    with its option at index ``otherwise[0]`` and probability ``otherwise[1]``.
    """
    def answer(questions: Sequence[Question]) -> DecisionResponse:
        answers = []
        for question in questions:
            option, probability = choices.get(question.id,
                                              (question.options[otherwise[0]], otherwise[1]))
            answers.append(answer_favouring(question, option, probability))
        return DecisionResponse(answers=tuple(answers), prompt_token_count=FAKE_PROMPT_TOKENS)

    return answer


class FakeDecisionLLM(DecisionLLM):
    """One decision model handed out by :class:`FakeDecisionLLMFactory`. It answers from the factory's queue."""

    def __init__(self, factory: "FakeDecisionLLMFactory") -> None:
        self._factory = factory

    async def decide(self, *, context: str, questions: Sequence[Question]) -> DecisionResponse:
        self._factory.contexts.append(context)
        self._factory.questions.append(list(questions))
        if self._factory.delay_seconds:
            await asyncio.sleep(self._factory.delay_seconds)
        answer = self._factory.next_answer()
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, DecisionResponse) else answer(questions)


class FakeDecisionLLMFactory:
    """
    Stands in for :func:`common_libs.llm.factory.get_decision_llm`.

    It hands out the queued answers in order (the last one repeats), and records how it was built and what it
    was asked. An answer is a :class:`DecisionResponse`, a :data:`DecisionAnswerer` or an exception to raise.
    """

    def __init__(self, *answers: DecisionResponse | DecisionAnswerer | Exception, delay_seconds: float = 0.0) -> None:
        self.answers = list(answers)
        self.delay_seconds = delay_seconds
        self.system_instructions: list[str | None] = []
        self.configs: list[DecisionLLMConfig] = []
        self.contexts: list[str] = []
        self.questions: list[list[Question]] = []

    def __call__(self, *,
                 system_instructions: str | None = None,
                 config: DecisionLLMConfig = DecisionLLMConfig()) -> FakeDecisionLLM:
        self.system_instructions.append(system_instructions)
        self.configs.append(config)
        return FakeDecisionLLM(self)

    @property
    def call_count(self) -> int:
        """How many times the fake decision model was actually asked something."""
        return len(self.questions)

    def next_answer(self) -> DecisionResponse | DecisionAnswerer | Exception:
        """The next queued answer. The last one repeats."""
        if not self.answers:
            raise AssertionError("The fake decision model was called more times than the test queued answers for")
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


SNAPSHOTS_DIR_NAME = "__snapshots__"
"""Where a snapshot of a built prompt is kept, next to the test that asserts on it."""

UPDATE_SNAPSHOTS_ENV_VAR = "UPDATE_SNAPSHOTS"
"""Set it to rewrite the snapshots instead of asserting against them, after an intended prompt change."""


def assert_matches_snapshot(actual: str, *, snapshot_path: Path) -> None:
    """
    Assert that ``actual`` is byte for byte what the snapshot holds.

    A prompt is the behaviour of an LLM stage, so every change to one has to be read and approved
    before it ships. Rerun with ``UPDATE_SNAPSHOTS=1`` to write the new text, then read the diff.

    :param actual: The text to check.
    :param snapshot_path: The file holding the approved text.
    """
    if os.environ.get(UPDATE_SNAPSHOTS_ENV_VAR):
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_text(actual, encoding="utf-8")
        return

    assert snapshot_path.is_file(), (
        f"There is no snapshot at {snapshot_path}. "
        f"Rerun with {UPDATE_SNAPSHOTS_ENV_VAR}=1 to write it, then read it before committing it.")
    expected = snapshot_path.read_text(encoding="utf-8")
    assert actual == expected, (
        f"The built text no longer matches the snapshot at {snapshot_path}. "
        f"If the change is intended, rerun with {UPDATE_SNAPSHOTS_ENV_VAR}=1 and review the diff.")


# ==============================================================================
# A session partway through an interview, as every prompt and stage test needs one
# ==============================================================================

AN_EXPERIENCE_ID = "exp_0"
AN_EXPERIENCE_TITLE = "Washing cars at a garage"
AN_EXPERIENCE_TYPE = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
A_RECORDED_TASK = "I cleaned the seats and the windows"
A_TOPIC_QUESTION = "What work have you done for someone else for pay?"
AN_ANSWER = "I washed cars at a garage in town."

A_TRANSCRIPT: list[tuple[str, str]] = [(A_TOPIC_QUESTION, AN_ANSWER)]
"""One question and one answer: the shortest transcript that still has something to read."""


def state_with_one_experience(*,
                              responsibilities: list[str] | None = None,
                              previous_questions: list[str] | None = None) -> HarnessSessionState:
    """A session on the bundled lite flow with one experience recorded."""
    state = HarnessSessionState.new(session_id=1, bundle=load_bundle())
    state.experiences.append(HarnessExperience(experience_id=AN_EXPERIENCE_ID,
                                               title=AN_EXPERIENCE_TITLE,
                                               experience_type=AN_EXPERIENCE_TYPE,
                                               responsibilities=responsibilities or []))
    state.turn_tracking.previous_questions.extend(previous_questions or [])
    return state


def adapted_directive(**overrides) -> NextDirective:
    """A move about the experience of `state_with_one_experience` that the Interviewer has to phrase."""
    return NextDirective.model_validate({
        "action": "ASK_DEPTH",
        "ask_mode": "adapted",
        "target": CurrentTarget(kind="experience", id=AN_EXPERIENCE_ID),
        "phase": "depth",
        "reason": "depth_new",
        "target_experience_id": AN_EXPERIENCE_ID,
        **overrides,
    })


def fixed_directive(**overrides) -> NextDirective:
    """A move whose wording comes straight from the YAML, so Stage 5 skips the LLM."""
    return NextDirective.model_validate({
        "action": "ASK_TOPIC",
        "ask_mode": "fixed",
        "target": CurrentTarget(kind="topic", id="own_account"),
        "base_text": "What have you done on your own to earn money?",
        "phase": "discovery",
        "reason": "topic_unasked",
        **overrides,
    })
