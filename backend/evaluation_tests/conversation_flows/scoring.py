"""
Scoring a finished conversation: the glue between the pure metrics and the LLM judges.

:func:`score_conversation` is the only place that knows which metrics need a judge and what to ask
it. Keeping it apart from ``metrics.py`` is what lets every metric stay pure and unit-tested, and
apart from the runner is what lets the pytest layer and the CLI score a conversation the same way.
"""
import logging

from app.conversation_flows.config.loader import load_flow_bundle
from app.conversation_flows.state import HarnessExperience
from evaluation_tests.conversation_flows import metrics
from evaluation_tests.conversation_flows.harness_chat_executor import ConversationRun
from evaluation_tests.conversation_flows.judges import (
    Judge,
    responsibility_covered_prompt,
    same_experience_prompt,
    style_prompt,
    task_supported_prompt,
)

logger = logging.getLogger(__name__)

NO_TRANSCRIPT = "(the conversation had not started)"

TRANSCRIPT_TURNS_FOR_CONTEXT = 6
"""How much of the conversation the style judge is shown. Enough to spot a repeat, short enough to be cheap."""


async def score_conversation(run: ConversationRun, *, judge: Judge) -> dict[str, float]:
    """
    Every metric for one conversation, as a flat mapping of name to number.

    Booleans are scored as ``1.0`` or ``0.0`` so that a persona's repeats, and the personas of a run,
    average into a rate without a special case anywhere.

    :param run: The finished conversation.
    :param judge: The judge to put the reader's questions to. Its failures are reported alongside.
    """
    state = run.harness_state
    if state is None:
        raise ValueError(f"the conversation of '{run.persona.id}' has no harness state: it never ran the flow")

    flow = load_flow_bundle(run.persona.flow_id, run.persona.region_context_id).flow.config
    ground_truth = run.persona.ground_truth.experiences

    matching = await _match(run, judge=judge)
    covered, supported = await _judge_responsibilities(run, matching=matching, judge=judge)
    style_verdicts = await _judge_style(run, flow=flow, judge=judge)

    return {
        # Spec adherence
        "topics_resolved_rate": metrics.topics_resolved_rate(state),
        "within_budget": float(metrics.within_budget(state)),
        "closed_correctly": float(metrics.closed_correctly(state, run.persona)),
        "unknown_clarified_once": float(metrics.unknown_clarified_once(run.traces)),
        "conversation_completed": float(run.completed),
        # Extraction
        "experience_recall": matching.recall,
        "experience_precision": matching.precision,
        "type_accuracy": metrics.type_accuracy(matching, state.experiences, ground_truth),
        "responsibility_recall": metrics.responsibility_recall(covered),
        "hallucinated_tasks_rate": metrics.hallucinated_tasks_rate(supported),
        "duplicate_experience_rate": metrics.duplicate_experience_rate(state.experiences),
        # Question quality
        "guardrail_violation_rate": metrics.guardrail_violation_rate(run.traces),
        "fallback_rate": metrics.fallback_rate(run.traces),
        "style_compliance": metrics.style_compliance(style_verdicts),
        # Outcome
        "skills_linked_rate": metrics.skills_linked_rate(state),
        "skills_report_buildable": float(metrics.skills_report_buildable(run.experiences)),
        "no_recommendations": float(metrics.no_recommendations(run.agent_types)),
        # Robustness and cost
        "error_turn_rate": metrics.error_turn_rate(run.traces),
        "llm_calls_per_turn": metrics.llm_calls_per_turn(run.traces),
        "tokens_per_conversation": float(metrics.tokens_per_conversation(run.traces)),
        "p95_turn_latency_s": metrics.p95_turn_latency_s(run.turn_latencies_s),
    }


# ==============================================================================
# The parts that need a reader
# ==============================================================================

async def _match(run: ConversationRun, *, judge: Judge) -> metrics.ExperienceMatching:
    """
    Pair the harness's experiences with the persona's, and let the judge break the ties.

    Title similarity decides the clear pairs for nothing, and only what it leaves over is put to the
    judge. A missed and a spurious experience are often the same work under a title that shares no
    words with the persona's, and scoring that as both a miss and a false positive would be wrong
    twice over.
    """
    matching = metrics.match_experiences(run.harness_state.experiences, run.persona.ground_truth.experiences)
    if not matching.missed or not matching.spurious:
        return matching

    pairs = [(truth_index, extracted_index)
             for truth_index in matching.missed for extracted_index in matching.spurious]
    verdicts = await judge.judge_all(
        [same_experience_prompt(run.persona.ground_truth.experiences[truth_index],
                                run.harness_state.experiences[extracted_index].title)
         for truth_index, extracted_index in pairs],
        on_failure=False)
    return metrics.apply_judged_titles(matching, dict(zip(pairs, verdicts)))


async def _judge_responsibilities(run: ConversationRun,
                                  *,
                                  matching: metrics.ExperienceMatching,
                                  judge: Judge) -> tuple[list[bool], list[bool]]:
    """
    Two readings of the ledger: what it is missing, and what it made up.

    :return: One verdict per ground-truth responsibility of a matched experience, and one per
        responsibility the harness recorded on any experience.
    """
    ground_truth = run.persona.ground_truth.experiences
    extracted = run.harness_state.experiences

    covered_prompts = [
        responsibility_covered_prompt(responsibility,
                                      recorded=list(extracted[extracted_index].responsibilities),
                                      experience_title=ground_truth[truth_index].title)
        for truth_index, extracted_index in sorted(matching.matched.items())
        for responsibility in ground_truth[truth_index].key_responsibilities]

    supported_prompts = [
        task_supported_prompt(responsibility,
                              user_messages=run.user_messages,
                              experience_title=experience.title)
        for experience in extracted for responsibility in experience.responsibilities]

    # A responsibility of work the harness never found is missing by definition, so it is not asked about.
    missed_responsibilities = [False for truth_index in matching.missed
                               for _ in ground_truth[truth_index].key_responsibilities]

    covered = await judge.judge_all(covered_prompts, on_failure=True) + missed_responsibilities
    supported = await judge.judge_all(supported_prompts, on_failure=True)
    return covered, supported


async def _judge_style(run: ConversationRun, *, flow, judge: Judge) -> list[bool]:
    """One verdict per question the harness phrased itself, against the flow's style rules."""
    questions = run.adapted_messages
    transcript = _transcript_of(run)
    return await judge.judge_all([style_prompt(question, flow=flow, transcript=transcript)
                                  for question in questions],
                                 on_failure=True)


def _transcript_of(run: ConversationRun) -> str:
    """The last few turns of the conversation, as plain text for a prompt."""
    recent = run.records[-TRANSCRIPT_TURNS_FOR_CONTEXT * 2:]
    lines = [f"{'Jobseeker' if record.actor.name == 'SIMULATED_USER' else 'Interviewer'}: {record.message}"
             for record in recent]
    return "\n".join(lines) or NO_TRANSCRIPT


def experience_titles(experiences: list[HarnessExperience]) -> list[str]:
    """The titles of a ledger, for a report line."""
    return [experience.title for experience in experiences]
