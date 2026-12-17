"""
The metrics a harness conversation is scored on. Every function here is pure.

They take a finished conversation (and, where a human would need to read the transcript, the verdicts
an LLM judge already gave) and return a number. Keeping them free of I/O is what lets ``test_metrics``
cover each of them with a hand-made conversation and no model, so a metric that is wrong fails in CI
rather than being quietly believed in a nightly report.

Rates are in ``[0, 1]``. A metric with nothing to measure returns the value that means "nothing went
wrong": a rate of violations with no turns to check is ``0.0``, a rate of successes with nothing to
succeed at is ``1.0``. The docstrings say which.
"""
import difflib
import re
from dataclasses import dataclass, field

from app.agent.experience import ExperienceEntity
from app.conversation_flows.state import HarnessExperience, HarnessSessionState, HarnessTurnTrace
from app.skills_report.types import ReportExperience, ReportSkill, ReportTimeline
from evaluation_tests.conversation_flows.personas import GroundTruthExperience, Persona

RESOLVED_TOPIC_STATUSES = ("COVERED", "EXHAUSTED")

TITLE_MATCH_THRESHOLD = 0.6
"""How alike two titles must be to count as the same piece of work. Tuned on the bundled personas."""

AGENTS_A_FLOW_MAY_USE = {"WELCOME_AGENT", "FLOW_HARNESS_AGENT", "FAREWELL_AGENT"}
"""Everything else means the session left the flow and could have been recommended something."""

_PUNCTUATION = re.compile(r"[^a-z0-9 ]+")
_WHITESPACE = re.compile(r"\s+")
_STOP_WORDS = frozenset({"a", "an", "and", "as", "at", "for", "from", "in", "my", "of", "on",
                         "the", "to", "with"})


# ==============================================================================
# Spec adherence
# ==============================================================================

def topics_resolved_rate(state: HarnessSessionState) -> float:
    """
    The share of the flow's topics that were settled, either answered or asked as often as allowed.

    A flow with no topics returns ``1.0``: there was nothing left unresolved.
    """
    if not state.topic_coverage:
        return 1.0
    resolved = sum(1 for coverage in state.topic_coverage.values()
                   if coverage.status in RESOLVED_TOPIC_STATUSES)
    return resolved / len(state.topic_coverage)


def within_budget(state: HarnessSessionState) -> bool:
    """Whether the interview stayed inside the question budget its flow sets."""
    return state.turn_tracking.questions_used <= state.turn_tracking.max_questions


def closed_correctly(state: HarnessSessionState, persona: Persona) -> bool:
    """
    Whether the interview ended, and ended for the reason this persona should have caused.

    A persona who asks to stop must close with ``user_requested_stop``; everyone else must close
    because the flow met its goals. Closing because the budget ran out or because the models failed
    is a failure, even though the person still got a message.
    """
    return state.finished and state.finish_reason == persona.expected_finish_reason


def unknown_clarified_once(traces: list[HarnessTurnTrace]) -> bool:
    """Whether no experience was asked to clarify its type more than the one time the spec allows."""
    asked: dict[str, int] = {}
    for trace in traces:
        if trace.directive is not None and trace.directive.action == "CLARIFY_TYPE":
            experience_id = trace.directive.target_experience_id or ""
            asked[experience_id] = asked.get(experience_id, 0) + 1
    return all(count < 2 for count in asked.values())


# ==============================================================================
# Extraction
# ==============================================================================

@dataclass
class ExperienceMatching:
    """Which of the harness's experiences line up with the persona's, and which do not."""
    matched: dict[int, int] = field(default_factory=dict)
    """Index in the ground truth -> index in what the harness extracted."""
    missed: list[int] = field(default_factory=list)
    """Indexes in the ground truth that nothing extracted matches."""
    spurious: list[int] = field(default_factory=list)
    """Indexes in what the harness extracted that no ground-truth experience matches."""

    @property
    def recall(self) -> float:
        """The share of the persona's work the harness found. ``1.0`` when they have none."""
        expected = len(self.matched) + len(self.missed)
        return 1.0 if expected == 0 else len(self.matched) / expected

    @property
    def precision(self) -> float:
        """The share of what the harness recorded that the persona really did. ``1.0`` when it recorded none."""
        extracted = len(self.matched) + len(self.spurious)
        return 1.0 if extracted == 0 else len(self.matched) / extracted


def match_experiences(extracted: list[HarnessExperience],
                      ground_truth: list[GroundTruthExperience]) -> ExperienceMatching:
    """
    Pair the harness's experiences with the persona's, on title similarity.

    Greedy, best pair first, so one experience cannot be claimed twice. Titles are normalized before
    they are compared, because "Selling mitumba" and "selling second-hand clothes at a stall" are the
    same work told twice; a judge is only needed when this is too strict, and
    :func:`apply_judged_titles` is how its verdicts are folded in.
    """
    scores = sorted(((_title_similarity(truth.title, candidate.title), truth_index, extracted_index)
                     for truth_index, truth in enumerate(ground_truth)
                     for extracted_index, candidate in enumerate(extracted)),
                    key=lambda scored: (-scored[0], scored[1], scored[2]))

    matching = ExperienceMatching()
    taken: set[int] = set()
    for score, truth_index, extracted_index in scores:
        if score < TITLE_MATCH_THRESHOLD or truth_index in matching.matched or extracted_index in taken:
            continue
        matching.matched[truth_index] = extracted_index
        taken.add(extracted_index)

    matching.missed = [index for index in range(len(ground_truth)) if index not in matching.matched]
    matching.spurious = [index for index in range(len(extracted)) if index not in taken]
    return matching


def apply_judged_titles(matching: ExperienceMatching,
                        judged_pairs: dict[tuple[int, int], bool]) -> ExperienceMatching:
    """
    Fold an LLM judge's verdicts on the leftovers into ``matching``.

    :param matching: What title similarity alone decided.
    :param judged_pairs: (ground-truth index, extracted index) -> whether the judge calls them the
        same piece of work. Only pairs that are still unmatched on both sides are taken.
    """
    resolved = ExperienceMatching(matched=dict(matching.matched))
    taken = set(matching.matched.values())
    for (truth_index, extracted_index), same in sorted(judged_pairs.items()):
        if same and truth_index not in resolved.matched and extracted_index not in taken:
            resolved.matched[truth_index] = extracted_index
            taken.add(extracted_index)

    expected = len(matching.matched) + len(matching.missed)
    extracted_count = len(matching.matched) + len(matching.spurious)
    resolved.missed = [index for index in range(expected) if index not in resolved.matched]
    resolved.spurious = [index for index in range(extracted_count) if index not in taken]
    return resolved


def type_accuracy(matching: ExperienceMatching,
                  extracted: list[HarnessExperience],
                  ground_truth: list[GroundTruthExperience]) -> float:
    """
    The share of matched experiences the harness gave the right experience type.

    The type is read from the harness's own ledger, not from the projected entity, because the flow's
    experience types are its own: ``SELF_EMPLOYMENT`` has no equal in the backend's ``WorkType`` and
    projects to nothing, which is a property of the projection, not of the extraction under test.

    Only matched experiences are scored: a type is meaningless for work that was never found, which
    ``experience_recall`` already counts. ``1.0`` when nothing matched.
    """
    if not matching.matched:
        return 1.0
    correct = sum(1 for truth_index, extracted_index in matching.matched.items()
                  if extracted[extracted_index].experience_type == ground_truth[truth_index].experience_type)
    return correct / len(matching.matched)


def responsibility_recall(covered: list[bool]) -> float:
    """
    The share of the persona's key responsibilities a judge found in the harness's ledger.

    :param covered: One verdict per ground-truth responsibility, across every experience.
        ``1.0`` when the persona declares none.
    """
    return 1.0 if not covered else sum(covered) / len(covered)


def hallucinated_tasks_rate(supported: list[bool]) -> float:
    """
    The share of recorded responsibilities that nothing the person said supports.

    :param supported: One verdict per recorded responsibility. ``0.0`` when none were recorded.
    """
    return 0.0 if not supported else sum(1 for is_supported in supported if not is_supported) / len(supported)


def duplicate_experience_rate(extracted: list[HarnessExperience]) -> float:
    """
    The share of recorded experiences that are another one told twice and should have been merged.

    ``0.0`` when fewer than two were recorded.
    """
    if len(extracted) < 2:
        return 0.0
    duplicates = 0
    for index, experience in enumerate(extracted):
        if any(_title_similarity(experience.title, earlier.title) >= TITLE_MATCH_THRESHOLD
               for earlier in extracted[:index]):
            duplicates += 1
    return duplicates / len(extracted)


# ==============================================================================
# Question quality
# ==============================================================================

def guardrail_violation_rate(traces: list[HarnessTurnTrace]) -> float:
    """
    The share of the harness's own questions whose first draft broke a guardrail.

    Fixed questions come from the YAML and never reach a model, so they are left out. ``0.0`` when the
    conversation had no adapted question at all.
    """
    adapted = _adapted_turns(traces)
    if not adapted:
        return 0.0
    return sum(1 for trace in adapted if trace.guardrail and trace.guardrail.violations) / len(adapted)


def fallback_rate(traces: list[HarnessTurnTrace]) -> float:
    """The share of the harness's own questions that fell back to a canned one. ``0.0`` when there were none."""
    adapted = _adapted_turns(traces)
    if not adapted:
        return 0.0
    return sum(1 for trace in adapted if trace.guardrail and trace.guardrail.used_fallback) / len(adapted)


def style_compliance(verdicts: list[bool]) -> float:
    """
    The share of the harness's own questions a judge found to follow the flow's style rules.

    :param verdicts: One verdict per adapted question. ``1.0`` when there were none to judge.
    """
    return 1.0 if not verdicts else sum(verdicts) / len(verdicts)


# ==============================================================================
# Outcome
# ==============================================================================

def skills_linked_rate(state: HarnessSessionState) -> float:
    """
    The share of collected experiences that came out with skills on them.

    ``1.0`` when the person had no work to collect, which is a valid conversation, not a failed one.
    """
    if not state.experiences:
        return 1.0
    linked = sum(1 for experience in state.experiences if experience.skills_linked and experience.top_skills)
    return linked / len(state.experiences)


def skills_report_buildable(experiences: list[ExperienceEntity]) -> bool:
    """
    Whether the projected experiences can be rendered as a Skills Report.

    The report is built by the frontend from ``GET /experiences`` and sent back to be rendered, so
    this builds the same models from the same experiences. A projection that loses a UUID or produces
    a work type the report does not know fails here instead of failing a jobseeker's download.
    """
    try:
        for experience in experiences:
            ReportExperience(UUID=experience.uuid,
                             experience_title=experience.experience_title,
                             normalized_experience_title=experience.normalized_experience_title,
                             company=experience.company,
                             location=experience.location,
                             work_type=experience.work_type.name if experience.work_type else None,
                             timeline=ReportTimeline(start=_timeline_part(experience, "start"),
                                                     end=_timeline_part(experience, "end")),
                             top_skills=[_a_report_skill(skill, index)
                                         for index, skill in enumerate(experience.top_skills)])
    except Exception:  # pylint: disable=broad-except  # any failure at all means the report cannot be built
        return False
    return True


def no_recommendations(agent_types: list[str]) -> bool:
    """Whether the session stayed inside the flow, i.e. no agent ran that could recommend anything."""
    return set(agent_types) <= AGENTS_A_FLOW_MAY_USE


# ==============================================================================
# Robustness and cost
# ==============================================================================

def error_turn_rate(traces: list[HarnessTurnTrace]) -> float:
    """The share of turns in which a model call failed. ``0.0`` when there were no turns."""
    return 0.0 if not traces else sum(1 for trace in traces if trace.is_error_turn) / len(traces)


def llm_calls_per_turn(traces: list[HarnessTurnTrace]) -> float:
    """How many model calls an average turn made, skill linking included. ``0.0`` when there were no turns."""
    return 0.0 if not traces else sum(len(trace.llm_calls) for trace in traces) / len(traces)


def tokens_per_conversation(traces: list[HarnessTurnTrace]) -> int:
    """Every prompt and response token the harness spent on the conversation."""
    return sum(call.prompt_token_count + call.response_token_count
               for trace in traces for call in trace.llm_calls)


def p95_turn_latency_s(latencies: list[float]) -> float:
    """
    The 95th percentile of how long a turn took, as the person experienced it.

    Nearest-rank, so it is always one of the measured turns. ``0.0`` when there were none.
    """
    if not latencies:
        return 0.0
    ordered = sorted(latencies)
    rank = max(1, -(-95 * len(ordered) // 100))  # ceil(0.95 * n), at least the first
    return ordered[rank - 1]


# ==============================================================================
# Helpers
# ==============================================================================

def _adapted_turns(traces: list[HarnessTurnTrace]) -> list[HarnessTurnTrace]:
    """The turns the harness phrased itself, which are the only ones a guardrail can reject."""
    return [trace for trace in traces
            if trace.directive is not None and trace.directive.ask_mode != "fixed"
            and trace.guardrail is not None]


def _normalize_title(title: str) -> set[str]:
    """A title as the set of words that carry its meaning, so wording and word order stop mattering."""
    cleaned = _WHITESPACE.sub(" ", _PUNCTUATION.sub(" ", title.lower())).strip()
    return {word for word in cleaned.split(" ") if word and word not in _STOP_WORDS}


def _title_similarity(one: str, other: str) -> float:
    """
    How alike two titles are, in ``[0, 1]``.

    The better of two readings: how many meaningful words they share, and how alike they look as
    strings. The first catches "Washing cars" against "Car washing at a garage"; the second catches
    a title that differs by a suffix or a typo.
    """
    words_one, words_other = _normalize_title(one), _normalize_title(other)
    overlap = (len(words_one & words_other) / min(len(words_one), len(words_other))
               if words_one and words_other else 0.0)
    return max(overlap, difflib.SequenceMatcher(None, one.lower(), other.lower()).ratio())


def _timeline_part(experience: ExperienceEntity, part: str) -> str:
    timeline = getattr(experience, "timeline", None)
    return getattr(timeline, part, None) or "" if timeline is not None else ""


def _a_report_skill(skill, order_index: int) -> ReportSkill:
    return ReportSkill(UUID=skill.UUID,
                       preferredLabel=skill.preferredLabel,
                       description=skill.description,
                       altLabels=list(skill.altLabels),
                       orderIndex=order_index)
