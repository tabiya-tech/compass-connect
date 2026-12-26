"""
The LLM judges the conversation evaluations use where a rule cannot decide.

Three things need a reader rather than a rule: whether a question follows the flow's style rules,
whether a responsibility the persona declares is in the harness's ledger however it was worded, and
whether a responsibility the harness recorded is actually supported by something the person said.

The style criteria are generated from the flow spec, never written out here. That is deliberate: a
product change to ``guidance.style_rules`` must change what the judge enforces, or the evaluation
would be measuring a spec nobody is running any more.
"""
import asyncio
import logging
from textwrap import dedent

from pydantic import BaseModel, Field

from app.agent.config import ModelTier
from app.conversation_flows.config.schemas import FlowConfig
from common_libs.llm.generative_models import GeminiGenerativeLLM
from common_libs.llm.models_utils import LLM, LLMConfig
from evaluation_tests.conversation_flows.personas import GroundTruthExperience

logger = logging.getLogger(__name__)

MAX_CONCURRENT_JUDGEMENTS = 8
"""How many judge calls may be in flight at once, so a long conversation does not open fifty."""


class Verdict(BaseModel):
    """One yes-or-no judgement, with the reason that justifies it."""
    reasoning: str = Field(description="One or two sentences of evidence for the verdict, written first.")
    verdict: bool = Field(description="True when the statement holds, False when it does not.")


class Judge:
    """
    Asks a model one yes-or-no question at a time, and never lets a failure stop the evaluation.

    A judge that cannot answer is not a conversation that failed. A failed call returns the forgiving
    verdict for that question, and the failure is logged and counted, so a report that was scored on
    a broken judge can be spotted rather than believed.
    """

    def __init__(self, *, llm: LLM | None = None,
                 model_tier: ModelTier = ModelTier.DEEP_REASONING) -> None:
        """
        :param llm: The model to ask. Tests pass a stub so that scoring can be exercised offline.
        :param model_tier: Which tier to judge with when no ``llm`` is given. Judging is the one place
            worth spending the deepest model on: a weak judge makes every metric it feeds meaningless.
        """
        self._llm = llm or GeminiGenerativeLLM(config=LLMConfig(model_tier=model_tier))
        self._limit = asyncio.Semaphore(MAX_CONCURRENT_JUDGEMENTS)
        self.failures = 0
        """How many judgements could not be made. Reported next to the metrics they fed."""

    async def judge(self, prompt: str, *, on_failure: bool) -> Verdict:
        """
        Put one question to the model.

        :param prompt: The question, which must be answerable with yes or no.
        :param on_failure: The verdict to return when the call fails.
        """
        async with self._limit:
            try:
                response = await self._llm.generate_content(prompt, response_schema=Verdict)
                return Verdict.model_validate_json(response.text)
            except Exception as error:  # pylint: disable=broad-except  # a judge must never fail the run
                self.failures += 1
                logger.warning("A judgement failed and is scored as %s: %s", on_failure, error)
                return Verdict(reasoning=f"The judgement failed: {error}", verdict=on_failure)

    async def judge_all(self, prompts: list[str], *, on_failure: bool) -> list[bool]:
        """Put every question at once and return the verdicts in the order they were asked."""
        if not prompts:
            return []
        verdicts = await asyncio.gather(*(self.judge(prompt, on_failure=on_failure) for prompt in prompts))
        return [verdict.verdict for verdict in verdicts]


# ==============================================================================
# The questions
# ==============================================================================

def style_prompt(question: str, *, flow: FlowConfig, transcript: str) -> str:
    """
    Ask whether one question the harness asked follows the flow's own style rules.

    The rules are read off the pinned flow, so this judges the spec that is running.
    """
    rules = "\n".join(f"{index}. {rule}" for index, rule in enumerate(flow.guidance.style_rules, start=1))
    return dedent(f"""\
        You are checking one question an interviewer asked a jobseeker against the style rules the
        interviewer must follow. Judge the question only, not the jobseeker's answers.

        The interviewer's audience:
        {flow.guidance.audience}

        The style rules, all of which must hold:
        {rules}

        The conversation so far, for context only:
        ---
        {transcript}
        ---

        The question to judge:
        ---
        {question}
        ---

        Answer True only if the question breaks none of the rules above. Answer False if it breaks
        even one of them, and name the rule it breaks in your reasoning.""")


def responsibility_covered_prompt(responsibility: str, *, recorded: list[str], experience_title: str) -> str:
    """Ask whether something the persona does is in what the harness recorded, however it was worded."""
    recorded_list = "\n".join(f"- {item}" for item in recorded) or "- (nothing was recorded)"
    return dedent(f"""\
        You are checking whether a record of someone's work captured one particular thing they do.
        Wording does not matter; meaning does.

        The work: {experience_title}

        What the record says they did:
        {recorded_list}

        The thing to look for:
        ---
        {responsibility}
        ---

        Answer True if any line of the record means the same thing, even in quite different words.
        Answer False if the record does not cover it at all.""")


def task_supported_prompt(responsibility: str, *, user_messages: list[str], experience_title: str) -> str:
    """Ask whether something the harness recorded is actually supported by what the person said."""
    said = "\n".join(f"- {message}" for message in user_messages) or "- (they said nothing)"
    return dedent(f"""\
        You are checking a record of someone's work for invented detail. The record must only contain
        what the person themselves said.

        The work: {experience_title}

        Everything the person said, in their own words:
        {said}

        The line of the record to check:
        ---
        {responsibility}
        ---

        Answer True if what they said supports this line, directly or by obvious paraphrase. Answer
        False if the line adds a task, a tool or a detail they never mentioned.""")


def same_experience_prompt(ground_truth: GroundTruthExperience, recorded_title: str) -> str:
    """Ask whether two titles name the same piece of work, when string similarity cannot tell."""
    responsibilities = ", ".join(ground_truth.key_responsibilities) or "(none given)"
    return dedent(f"""\
        You are deciding whether two descriptions name the same piece of work for the same person.

        The first: "{ground_truth.title}" (which involves: {responsibilities})
        The second: "{recorded_title}"

        Answer True only if they are the same piece of work told in different words. Answer False if
        they are two different pieces of work, even when they are similar in kind.""")


def welcoming_prompt(message: str) -> str:
    """Ask whether the opening message of an interview reads as a friendly welcome."""
    return dedent(f"""\
        You are checking the first message an interviewer sends to a young jobseeker on their phone.

        The message:
        ---
        {message}
        ---

        Answer True only if it greets the person and sounds warm and natural, like a kind person
        talking. Answer False if it has no greeting, or reads like a form or an official letter.""")


def repeated_wording_prompt(question: str, *, previous_questions: list[str], experience_title: str) -> str:
    """Ask whether a follow-up about ``experience_title`` is worded differently from the questions before it."""
    asked = "\n".join(f"- {previous}" for previous in previous_questions)
    return dedent(f"""\
        You are checking whether an interviewer's next question sounds repetitive after the earlier ones.
        Judge the wording, not the topic.

        The work they are all about: {experience_title}

        The questions already asked:
        {asked}

        The next question:
        ---
        {question}
        ---

        Answer True if it opens differently from the earlier questions, does not reuse their sentence
        pattern, and does not write out the full name of the work again. A short pointer to the work,
        such as "the cars" or "there", is fine. Answer False if it starts with the same clause as one of
        them, is one of them with only the details swapped, or writes out the full name of the work.""")


def language_prompt(message: str, *, language: str) -> str:
    """Ask whether a message the interviewer wrote is written in ``language`` and in nothing else."""
    return dedent(f"""\
        You are checking which language a message an interviewer sent to a jobseeker is written in.

        The language it must be written in: {language}

        The message:
        ---
        {message}
        ---

        Answer True only if the whole message is written in {language}. A single local word for a
        job or a place, such as a word the jobseeker used, is allowed. Answer False if the message,
        or any whole sentence or phrase of it, is in another language, and name that language in
        your reasoning.""")
