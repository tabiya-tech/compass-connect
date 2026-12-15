"""
Writing down what a conversation evaluation found: one folder per conversation, one report per run.

A report is read by a person deciding whether a change to a flow spec or to a prompt is an
improvement, so it has to say three things at once: what the numbers are, which thresholds they
miss, and how they compare with the baseline. Everything else belongs in the per-conversation
folders, which are where you go once a number looks wrong.
"""
import json
import os
from dataclasses import dataclass, field
from statistics import mean

from evaluation_tests.conversation_flows import thresholds
from evaluation_tests.conversation_flows.harness_chat_executor import ConversationRun
from evaluation_tests.conversation_libs.evaluators.evaluation_result import Actor
from evaluation_tests.conversation_libs.fake_conversation_context import FakeConversationContext, save_conversation

TRANSCRIPT_TITLE = "Harness conversation evaluation"

METRICS_FILE = "metrics.json"
TRACE_FILE = "harness_turns.json"
REPORT_JSON = "report.json"
REPORT_MARKDOWN = "report.md"

IMPROVEMENT_EPSILON = 0.0005
"""Changes smaller than this are shown as unchanged, so rounding noise does not read as movement."""


@dataclass
class Aggregate:
    """One metric over every conversation of a run."""
    metric: str
    values: list[float] = field(default_factory=list)

    @property
    def mean(self) -> float:
        """The figure a threshold is checked against."""
        return mean(self.values) if self.values else 0.0

    @property
    def worst(self) -> float:
        """The smallest value seen, which is what a ``min`` threshold is really about."""
        return min(self.values) if self.values else 0.0

    @property
    def best(self) -> float:
        """The largest value seen."""
        return max(self.values) if self.values else 0.0


# ==============================================================================
# One conversation
# ==============================================================================

def save_run(run: ConversationRun, *, metrics: dict[str, float], folder: str) -> None:
    """
    Write one conversation's transcript, turn trace and metrics into ``folder``.

    The transcript is saved through the existing evaluation library, so a harness conversation reads
    the same way as every other evaluation transcript in the repository.
    """
    os.makedirs(folder, exist_ok=True)

    context = FakeConversationContext()
    if run.records:
        context.fill_conversation(run.records, summary="")
    save_conversation(context, title=f"{TRANSCRIPT_TITLE}: {run.persona.id}", folder_path=folder)

    _write_json(os.path.join(folder, TRACE_FILE),
                {"persona": run.persona.id,
                 "flow_id": run.persona.flow_id,
                 "repeat": run.repeat,
                 "completed": run.completed,
                 "agent_types": run.agent_types,
                 "finish_reason": run.harness_state.finish_reason if run.harness_state else None,
                 "questions_used": (run.harness_state.turn_tracking.questions_used
                                    if run.harness_state else None),
                 "turns": [trace.model_dump(mode="json") for trace in run.traces],
                 "experiences": [experience.model_dump(mode="json")
                                 for experience in (run.harness_state.experiences if run.harness_state else [])]})
    _write_json(os.path.join(folder, METRICS_FILE), metrics)


# ==============================================================================
# A whole run
# ==============================================================================

def aggregate(scores: list[dict[str, float]]) -> dict[str, Aggregate]:
    """Every metric of every conversation, gathered by metric name."""
    gathered: dict[str, Aggregate] = {}
    for score in scores:
        for metric, value in score.items():
            gathered.setdefault(metric, Aggregate(metric=metric)).values.append(value)
    return gathered


def write_report(*,  # pylint: disable=too-many-arguments  # keyword-only: one per section of the report
                 folder: str,
                 flow_id: str,
                 aggregates: dict[str, Aggregate],
                 per_conversation: list[dict[str, object]],
                 profile: thresholds.ThresholdProfile,
                 baseline: dict[str, float] | None = None,
                 judge_failures: int = 0) -> list[thresholds.Failure]:
    """
    Write ``report.json`` and ``report.md`` into ``folder``, and return the thresholds that were missed.

    :param folder: Where to write. Created if it does not exist.
    :param flow_id: The flow that was evaluated, for the heading.
    :param aggregates: Every metric over every conversation.
    :param per_conversation: One row per conversation, for the detail table.
    :param profile: The thresholds the means are checked against.
    :param baseline: The means of an earlier run, to compare against.
    :param judge_failures: How many LLM judgements could not be made, which the report must disclose.
    """
    os.makedirs(folder, exist_ok=True)
    means = {metric: value.mean for metric, value in aggregates.items()}
    failures = thresholds.failures(means, profile)
    missing = thresholds.missing_metrics(means, profile)

    _write_json(os.path.join(folder, REPORT_JSON), {
        "flow_id": flow_id,
        "conversations": len(per_conversation),
        "judge_failures": judge_failures,
        "metrics": {metric: {"mean": value.mean, "min": value.worst, "max": value.best,
                             "values": value.values}
                    for metric, value in sorted(aggregates.items())},
        "failures": [str(failure) for failure in failures],
        "missing_metrics": missing,
        "per_conversation": per_conversation,
    })

    with open(os.path.join(folder, REPORT_MARKDOWN), "w", encoding="utf-8") as report:
        report.write(_markdown(flow_id=flow_id, aggregates=aggregates, profile=profile,
                               failures=failures, missing=missing, baseline=baseline,
                               per_conversation=per_conversation, judge_failures=judge_failures))
    return failures


def _markdown(*,  # pylint: disable=too-many-arguments  # it renders one section per argument
              flow_id: str,
              aggregates: dict[str, Aggregate],
              profile: thresholds.ThresholdProfile,
              failures: list[thresholds.Failure],
              missing: list[str],
              baseline: dict[str, float] | None,
              per_conversation: list[dict[str, object]],
              judge_failures: int) -> str:
    failed_metrics = {failure.metric for failure in failures}
    lines = [f"# Harness evaluation: `{flow_id}`", "",
             f"{len(per_conversation)} conversation(s). "
             f"**{'FAIL' if failures else 'PASS'}** on {len(profile.metrics)} threshold(s).", ""]

    if judge_failures:
        lines += [f"> {judge_failures} LLM judgement(s) failed and were scored forgivingly. "
                  f"The judged metrics below are an upper bound.", ""]
    if missing:
        lines += [f"> The thresholds name {missing}, which this run did not produce. "
                  f"Either the metric was renamed or the scoring changed.", ""]

    header = "| Metric | Mean | Min | Max | Threshold | Result |"
    if baseline:
        header = "| Metric | Mean | Min | Max | Threshold | Result | vs baseline |"
    lines += [header, "|" + "---|" * (header.count("|") - 1)]

    for metric, value in sorted(aggregates.items()):
        limit = profile.metrics.get(metric, thresholds.Limit())
        row = [f"`{metric}`", f"{value.mean:.3f}", f"{value.worst:.3f}", f"{value.best:.3f}",
               _limit_text(limit), _result_text(metric, limit, failed_metrics)]
        if baseline:
            row.append(_change_text(value.mean, baseline.get(metric)))
        lines.append("| " + " | ".join(row) + " |")

    if failures:
        lines += ["", "## Thresholds missed", ""] + [f"- {failure}" for failure in failures]

    lines += ["", "## Conversations", "",
              "| Persona | Repeat | Finished | Reason | Questions | Experiences |",
              "|---|---|---|---|---|---|"]
    for row in per_conversation:
        lines.append("| " + " | ".join(str(row.get(key, "")) for key in
                                       ("persona", "repeat", "completed", "finish_reason",
                                        "questions_used", "experiences")) + " |")

    lines += ["", "## Why these thresholds", "", profile.rationale.strip() or "(not written down yet)", ""]
    return "\n".join(lines)


def _limit_text(limit: thresholds.Limit) -> str:
    if limit.min is not None:
        return f"≥ {limit.min}"
    if limit.max is not None:
        return f"≤ {limit.max}"
    return "report only"


def _result_text(metric: str, limit: thresholds.Limit, failed: set[str]) -> str:
    if limit.is_reported_only:
        return "—"
    return "FAIL" if metric in failed else "pass"


def _change_text(value: float, baseline_value: float | None) -> str:
    if baseline_value is None:
        return "new"
    change = value - baseline_value
    if abs(change) < IMPROVEMENT_EPSILON:
        return "unchanged"
    return f"{change:+.3f}"


def summarize(run: ConversationRun) -> dict[str, object]:
    """One row of the report's conversation table."""
    state = run.harness_state
    return {
        "persona": run.persona.id,
        "repeat": run.repeat,
        "completed": run.completed,
        "finish_reason": state.finish_reason if state else None,
        "questions_used": state.turn_tracking.questions_used if state else None,
        "experiences": len(state.experiences) if state else 0,
        "user_messages": sum(1 for record in run.records if record.actor == Actor.SIMULATED_USER),
    }


def _write_json(path: str, payload: object) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
