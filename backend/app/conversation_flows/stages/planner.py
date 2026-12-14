"""
Stage 4: :class:`YamlFlowPlanner`.

Pure Python. No I/O, no LLM, no ``ISkillLinker``. Given the state before and after Stage 3 plus the
Extractor's result, the planner settles what the previous question achieved, checks the hard stops,
walks the priority cascade (spec section 5.3 step 4) and returns a single :class:`NextDirective`
together with the experiences the orchestrator should link skills for.

Nothing here is flow-specific: every topic, type, question and label comes from the pinned bundle.
Each move carries a short ``reason`` tag from :data:`PLANNER_REASONS` so a directive stream can be
read, diffed and replayed.
"""
from typing import Literal, get_args

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import (
    UNKNOWN_EXPERIENCE_TYPE,
    BreadthConfig,
    BreadthEndCondition,
    DepthConfig,
    FlowConfig,
    TopicConfig,
)
from app.conversation_flows.state import (
    CurrentTarget,
    DepthEndedBy,
    ExtractionResult,
    FinishReason,
    HarnessExperience,
    HarnessSessionState,
    NextDirective,
    Phase,
    PlanResult,
    TurnDiff,
)

PlannerReason = Literal[
    "opener",
    "topic_unasked",
    "topic_follow_up",
    "rephrase",
    "clarify_unknown",
    "reserve_deadline",
    "breadth",
    "depth_sticky",
    "depth_new",
    "budget_reached",
    "user_requested_stop",
    "all_goals_met",
]
"""Every trace tag the planner can stamp on a directive."""

PLANNER_REASONS: tuple[str, ...] = get_args(PlannerReason)

TOPIC_LABEL_PLACEHOLDER = "{topic_label}"
"""Filled in with ``topic.label`` when the follow-up question is built."""


class YamlFlowPlanner:
    """A :class:`~app.conversation_flows.protocols.FlowPlanner` driven entirely by a pinned flow bundle."""

    def __init__(self, bundle: FlowBundle) -> None:
        self._bundle = bundle
        self._flow: FlowConfig = bundle.flow.config

    # ==========================================================================
    # Turn 0 (spec section 5.2)
    # ==========================================================================

    def plan_opener(self, state: HarnessSessionState) -> NextDirective:
        """The first move of the session. Does not use the question budget."""
        opener = self._flow.opener
        state.turn_tracking.phase = "opener"

        if opener.ask_first_topic:
            first_topic = self._flow.topics[0]
            target = CurrentTarget(kind="topic", id=first_topic.id)
            state.topic_coverage[first_topic.id].attempts = 1
            state.turn_tracking.active_topic_index = 0
            state.turn_tracking.current_target = target
            return NextDirective(
                action="ASK_TOPIC",
                ask_mode=opener.ask_mode,
                target=target,
                base_text=_join_text(opener.intro, first_topic.question),
                phase="opener",
                reason="opener",
            )

        state.turn_tracking.current_target = None
        return NextDirective(
            action="ASK_BREADTH" if self._flow.breadth_active else "ASK_TOPIC",
            ask_mode=opener.ask_mode,
            target=None,
            base_text=_join_text(opener.intro, opener.question),
            phase="opener",
            reason="opener",
        )

    # ==========================================================================
    # Turn 1+ (spec section 5.3)
    # ==========================================================================

    def plan_turn(self,
                  *,
                  state_before: HarnessSessionState,
                  state_after: HarnessSessionState,
                  extraction: ExtractionResult,
                  user_message: str) -> PlanResult:
        """Decide the next move. ``state_after`` is updated in place."""
        diff = self._compute_diff(state_before, state_after)
        self._settle_previous_target(state_before, state_after, diff, user_message)

        directive = self._check_hard_stops(state_after, extraction)
        if directive is None:
            directive = self._priority_cascade(state_after, extraction, diff)

        return self._apply_directive(state_after, directive)

    # ==========================================================================
    # Step 1: diff
    # ==========================================================================

    def _compute_diff(self, before: HarnessSessionState, after: HarnessSessionState) -> TurnDiff:
        """What Stage 3 changed in the ledger."""
        before_by_id = {exp.experience_id: exp for exp in before.experiences}
        experiences_added: list[str] = []
        experiences_updated: list[str] = []
        tasks_added_by_exp: dict[str, list[str]] = {}

        for after_exp in after.experiences:
            before_exp = before_by_id.get(after_exp.experience_id)
            if before_exp is None:
                experiences_added.append(after_exp.experience_id)
                if after_exp.responsibilities:
                    tasks_added_by_exp[after_exp.experience_id] = list(after_exp.responsibilities)
                continue
            new_tasks = after_exp.responsibilities[len(before_exp.responsibilities):]
            if new_tasks:
                tasks_added_by_exp[after_exp.experience_id] = list(new_tasks)
            if new_tasks or before_exp.title != after_exp.title or before_exp.experience_type != after_exp.experience_type:
                experiences_updated.append(after_exp.experience_id)

        topics_newly_covered = [
            topic_id for topic_id, coverage in after.topic_coverage.items()
            if coverage.status == "COVERED" and before.topic_coverage[topic_id].status != "COVERED"
        ]

        return TurnDiff(
            experiences_added=experiences_added,
            experiences_updated=experiences_updated,
            tasks_added_by_exp=tasks_added_by_exp,
            topics_newly_covered=topics_newly_covered,
            topics_touched_indirectly=self._topics_touched_indirectly(after, experiences_added),
            addressed_current_target=self._was_target_addressed(before, after, experiences_added),
        )

    def _topics_touched_indirectly(self, after: HarnessSessionState, experiences_added: list[str]) -> list[str]:
        """The topics, other than the one being asked about, that this turn's new experiences belong to."""
        active_topic_id = self._active_topic_id(after)
        covers_by_type = self._topic_ids_by_experience_type()
        touched: list[str] = []
        for exp_id in experiences_added:
            experience_type = after.find_experience(exp_id).experience_type
            for topic_id in covers_by_type.get(experience_type, ()):
                if topic_id != active_topic_id and topic_id not in touched:
                    touched.append(topic_id)
        return touched

    @staticmethod
    def _was_target_addressed(before: HarnessSessionState,
                              after: HarnessSessionState,
                              experiences_added: list[str]) -> bool:
        """``True`` when the person's answer moved the thing the previous question asked about."""
        target = before.turn_tracking.current_target
        if target is None or target.id is None:
            return bool(experiences_added)
        if target.kind in ("topic", "topic_follow_up", "breadth"):
            if experiences_added:
                return True
            return after.topic_coverage[target.id].status == "COVERED" \
                if target.id in after.topic_coverage else False
        if target.kind == "experience":
            before_exp = before.find_experience(target.id)
            after_exp = after.find_experience(target.id)
            if before_exp is None or after_exp is None:
                return False
            return len(after_exp.responsibilities) > len(before_exp.responsibilities)
        # "unknown_type" is the only kind left that names something: a "closing" target has no id.
        after_exp = after.find_experience(target.id)
        return after_exp is not None and after_exp.experience_type != UNKNOWN_EXPERIENCE_TYPE

    # ==========================================================================
    # Step 2: settle the previous target
    # ==========================================================================

    def _settle_previous_target(self,
                                before: HarnessSessionState,
                                after: HarnessSessionState,
                                diff: TurnDiff,
                                user_message: str) -> None:
        """Record Q&A, move topic coverage along, close out depth and mark clarifications done."""
        target = before.turn_tracking.current_target
        self._record_questions_and_answers(before, after, diff, user_message)
        self._upgrade_indirect_topics(after, diff)
        if target is None:
            return
        if target.kind == "topic":
            self._settle_topic(after, diff, target.id)
        elif target.kind == "topic_follow_up":
            self._settle_topic_follow_up(after, diff, target.id)
        elif target.kind == "unknown_type":
            self._settle_unknown_type(after, target.id)
        elif target.kind == "experience":
            self._settle_depth(after, diff, target.id)
        self._complete_experiences_at_task_target(after)

    def _record_questions_and_answers(self,
                                      before: HarnessSessionState,
                                      after: HarnessSessionState,
                                      diff: TurnDiff,
                                      user_message: str) -> None:
        """Attach the (question, answer) pair to every experience this turn created, changed or asked about."""
        question = before.turn_tracking.last_assistant_message
        if question is None:
            return
        touched = list(dict.fromkeys(diff.experiences_added + diff.experiences_updated))
        target = before.turn_tracking.current_target
        if target is not None and target.kind in ("experience", "unknown_type") and target.id and target.id not in touched:
            touched.append(target.id)
        for exp_id in touched:
            experience = after.find_experience(exp_id)
            if experience is not None:
                experience.questions_and_answers.append((question, user_message))

    def _upgrade_indirect_topics(self, after: HarnessSessionState, diff: TurnDiff) -> None:
        """A topic the person volunteered an experience for, while we were asking about another one, becomes PARTIAL."""
        for topic_id in diff.topics_touched_indirectly:
            coverage = after.topic_coverage[topic_id]
            if coverage.status == "NOT_COVERED":
                coverage.status = "PARTIAL"
                coverage.reason = "volunteered_while_on_another_topic"

    def _settle_topic(self, after: HarnessSessionState, diff: TurnDiff, topic_id: str | None) -> None:
        topic = self._topic_by_id(topic_id)
        if topic is None:
            return
        coverage = after.topic_coverage[topic.id]
        if diff.addressed_current_target:
            if coverage.status not in ("COVERED", "EXHAUSTED"):
                coverage.status = "COVERED"
                coverage.reason = "answered"
            return
        coverage.attempts += 1
        if coverage.attempts >= topic.max_discovery_attempts and coverage.status not in ("COVERED", "EXHAUSTED"):
            coverage.status = "EXHAUSTED"
            coverage.reason = "max_discovery_attempts"

    def _settle_topic_follow_up(self, after: HarnessSessionState, diff: TurnDiff, topic_id: str | None) -> None:
        if topic_id is None or topic_id not in after.topic_coverage:
            return
        coverage = after.topic_coverage[topic_id]
        coverage.follow_up_asked = True
        coverage.follow_up_count += 1
        if not diff.experiences_added:
            coverage.follow_up_dry = True

    @staticmethod
    def _settle_unknown_type(after: HarnessSessionState, experience_id: str | None) -> None:
        """The clarification is one-shot: asked once, never asked again, whatever the answer was."""
        experience = after.find_experience(experience_id or "")
        if experience is not None:
            experience.unknown_type_clarified = True

    def _settle_depth(self, after: HarnessSessionState, diff: TurnDiff, experience_id: str | None) -> None:
        experience = after.find_experience(experience_id or "")
        depth = self._active_depth()
        if experience is None or depth is None:
            return
        experience.depth_questions_asked += 1
        if diff.tasks_added_by_exp.get(experience.experience_id):
            experience.attempts_without_new_info = 0
        else:
            experience.attempts_without_new_info += 1

        if depth.task_target is not None and len(experience.responsibilities) >= depth.task_target:
            _complete(experience, "task_target")
        elif (depth.stop_when_no_new_info
              and experience.depth_questions_asked >= depth.min_questions_before_stop
              and experience.attempts_without_new_info >= depth.max_attempts_without_new_info):
            _complete(experience, "no_new_info")
        elif experience.depth_questions_asked >= depth.questions_per_experience:
            _complete(experience, "questions_per_experience")

    def _complete_experiences_at_task_target(self, after: HarnessSessionState) -> None:
        """Any experience that already meets ``task_target`` is complete, even if it was never the depth target."""
        depth = self._active_depth()
        if depth is None or depth.task_target is None:
            return
        for experience in after.experiences:
            if experience.status == "COLLECTING" and len(experience.responsibilities) >= depth.task_target:
                _complete(experience, "task_target")

    # ==========================================================================
    # Step 3: hard stops
    # ==========================================================================

    def _check_hard_stops(self, state: HarnessSessionState, extraction: ExtractionResult) -> NextDirective | None:
        if state.turn_tracking.questions_remaining == 0:
            return self._close("budget_reached")
        if extraction.intent == "USER_REQUESTED_STOP":
            return self._close("user_requested_stop")
        return None

    # ==========================================================================
    # Step 4: priority cascade
    # ==========================================================================

    def _priority_cascade(self,
                          state: HarnessSessionState,
                          extraction: ExtractionResult,
                          diff: TurnDiff) -> NextDirective:
        return (self._rephrase_topic(state, extraction, diff)
                or self._clarify_unknown_type(state)
                or self._reserve_deadline(state)
                or self._run_strategy(state))

    def _rephrase_topic(self,
                        state: HarnessSessionState,
                        extraction: ExtractionResult,
                        diff: TurnDiff) -> NextDirective | None:
        """The person asked what we meant: ask the same topic again, in our own words."""
        if extraction.intent != "ASKED_CLARIFICATION" or diff.addressed_current_target:
            return None
        target = state.turn_tracking.current_target
        if target is None or target.kind != "topic":
            return None
        topic = self._topic_by_id(target.id)
        if topic is None or state.topic_coverage[topic.id].status == "EXHAUSTED":
            return None
        return NextDirective(
            action="ASK_TOPIC",
            ask_mode="adapted",
            target=CurrentTarget(kind="topic", id=topic.id, is_rephrase=True),
            base_text=topic.question,
            phase="discovery",
            reason="rephrase",
        )

    def _clarify_unknown_type(self, state: HarnessSessionState) -> NextDirective | None:
        """One question, once per experience, to resolve an UNKNOWN type."""
        clarify = self._flow.strategy.clarify_unknown_type
        if clarify is None or not clarify.enabled:
            return None
        experience = next((exp for exp in state.experiences
                           if exp.experience_type == UNKNOWN_EXPERIENCE_TYPE and not exp.unknown_type_clarified), None)
        if experience is None:
            return None
        return NextDirective(
            action="CLARIFY_TYPE",
            ask_mode="adapted",
            target=CurrentTarget(kind="unknown_type", id=experience.experience_id),
            phase="discovery",
            guidance_override=clarify.guidance,
            reason="clarify_unknown",
            target_experience_id=experience.experience_id,
        )

    def _reserve_deadline(self, state: HarnessSessionState) -> NextDirective | None:
        """Force the pending topics out before the budget gets too tight to ask them at all."""
        reserve = self._flow.strategy.reserve_questions_after_topics
        if reserve is None:
            return None
        pending = self._pending_topics(state)
        if not pending or state.turn_tracking.questions_remaining > len(pending) + reserve:
            return None
        return self._ask_topic(pending[0], state, reason="reserve_deadline")

    # ----- strategy state machines (spec section 5.3 step 4.5) -----

    def _run_strategy(self, state: HarnessSessionState) -> NextDirective:
        order = self._flow.strategy.order
        if order == "breadth_first":
            # The schema guarantees a flow with this order has an enabled breadth block.
            return self._run_breadth_first(state, self._flow.breadth)
        # by_topic and one_experience_at_a_time walk the topics the same way; they differ only in
        # whether the topic follow-up comes before depth (by_topic) or after it (one_experience_at_a_time).
        return self._run_by_topic(state, follow_up_before_depth=order == "by_topic")

    def _run_by_topic(self, state: HarnessSessionState, *, follow_up_before_depth: bool) -> NextDirective:
        pending = self._pending_topics(state)
        active_topic = self._topic_by_id(self._active_topic_id(state))

        if active_topic is not None and active_topic in pending:
            return self._ask_topic(active_topic, state, reason="topic_unasked")

        if active_topic is not None:
            steps = (self._topic_follow_up, self._depth_in_topic) if follow_up_before_depth \
                else (self._depth_in_topic, self._topic_follow_up)
            for step in steps:
                directive = step(state, active_topic)
                if directive is not None:
                    return directive

        if pending:
            return self._ask_topic(pending[0], state, reason="topic_unasked")

        # End-of-topics sweep: finish any experience still being collected, wherever it was reported.
        return self._depth_anywhere(state) or self._close("all_goals_met")

    def _run_breadth_first(self, state: HarnessSessionState, breadth: BreadthConfig) -> NextDirective:
        if not self._breadth_phase_over(state, breadth):
            pending = self._pending_topics(state)
            if pending:
                return self._ask_topic(pending[0], state, reason="topic_unasked", phase="breadth")
            return NextDirective(
                action="ASK_BREADTH",
                ask_mode="adapted",
                target=CurrentTarget(kind="breadth"),
                phase="breadth",
                reason="breadth",
            )
        return self._depth_anywhere(state) or self._close("all_goals_met")

    def _breadth_phase_over(self, state: HarnessSessionState, breadth: BreadthConfig) -> bool:
        """
        Breadth is over once its question budget is spent, or once every ``ends_early_when`` condition holds.

        In a ``breadth_first`` flow every question before depth belongs to the breadth phase, so
        ``questions_used`` is the breadth question count. ``agent_done`` is not decided here: it comes
        from the Interviewer, so the orchestrator owns it and the planner skips it.
        """
        # Once the interview has moved on to depth it never goes back to collecting.
        if state.turn_tracking.phase in ("depth", "closing"):
            return True
        if state.turn_tracking.questions_used >= breadth.max_questions:
            return True
        if not breadth.ends_early_when or not state.experiences:
            return False
        return all(self._breadth_condition_met(state, condition) for condition in breadth.ends_early_when)

    def _breadth_condition_met(self, state: HarnessSessionState, condition: BreadthEndCondition) -> bool:
        if condition == "all_topics_asked":
            return not self._pending_topics(state)
        if condition == "all_experiences_have_tasks":
            return all(exp.responsibilities for exp in state.experiences)
        if condition == "all_experiences_asked":
            return all(exp.questions_and_answers for exp in state.experiences)
        return True  # agent_done: the Interviewer decides it, so it never holds breadth back here.

    # ----- topics -----

    def _pending_topics(self, state: HarnessSessionState) -> list[TopicConfig]:
        """The topics still worth asking, in flow order, per each topic's ``policy``."""
        pending: list[TopicConfig] = []
        for topic in self._flow.topics:
            status = state.topic_coverage[topic.id].status
            if status in ("COVERED", "EXHAUSTED"):
                continue
            if status == "PARTIAL" and topic.policy == "skip_if_answered":
                continue
            pending.append(topic)
        return pending

    def _ask_topic(self,
                   topic: TopicConfig,
                   state: HarnessSessionState,
                   *,
                   reason: PlannerReason,
                   phase: Phase = "discovery") -> NextDirective:
        partial = state.topic_coverage[topic.id].status == "PARTIAL"
        return NextDirective(
            action="ASK_TOPIC",
            ask_mode="adapted" if (topic.policy == "adapt_if_partial" and partial) else topic.ask_mode,
            target=CurrentTarget(kind="topic", id=topic.id),
            base_text=topic.question,
            phase=phase,
            reason=reason,
        )

    def _topic_follow_up(self, state: HarnessSessionState, topic: TopicConfig) -> NextDirective | None:
        """The one "anything else?" question per topic. Repeats only while the flow keeps finding new experiences."""
        follow_up = self._flow.strategy.topic_follow_up
        if follow_up is None:
            return None
        coverage = state.topic_coverage[topic.id]
        if coverage.follow_up_dry:
            return None
        if coverage.follow_up_asked and self._flow.strategy.order != "one_experience_at_a_time":
            return None
        if not any(exp.reported_under_topic_id == topic.id for exp in state.experiences):
            return None
        return NextDirective(
            action="ASK_TOPIC_FOLLOW_UP",
            ask_mode=follow_up.ask_mode,
            target=CurrentTarget(kind="topic_follow_up", id=topic.id),
            base_text=follow_up.question.replace(TOPIC_LABEL_PLACEHOLDER, topic.label),
            phase="discovery",
            reason="topic_follow_up",
        )

    # ----- depth (spec section 5.3 step 4.6) -----

    def _depth_in_topic(self, state: HarnessSessionState, topic: TopicConfig) -> NextDirective | None:
        return self._next_depth(state, [exp for exp in state.experiences
                                        if exp.status == "COLLECTING" and exp.reported_under_topic_id == topic.id])

    def _depth_anywhere(self, state: HarnessSessionState) -> NextDirective | None:
        return self._next_depth(state, [exp for exp in state.experiences if exp.status == "COLLECTING"])

    def _next_depth(self, state: HarnessSessionState, candidates: list[HarnessExperience]) -> NextDirective | None:
        """The depth target stays sticky until it is COMPLETE; otherwise pick the first by ``depth.order``."""
        depth = self._active_depth()
        if depth is None or not candidates:
            return None
        target = state.turn_tracking.current_target
        if target is not None and target.kind == "experience":
            sticky = next((exp for exp in candidates if exp.experience_id == target.id), None)
            if sticky is not None:
                return self._ask_depth(sticky, depth, reason="depth_sticky")
        return self._ask_depth(self._order_candidates(candidates, depth)[0], depth, reason="depth_new")

    def _ask_depth(self, experience: HarnessExperience, depth: DepthConfig, *, reason: PlannerReason) -> NextDirective:
        return NextDirective(
            action="ASK_DEPTH",
            ask_mode="adapted",
            target=CurrentTarget(kind="experience", id=experience.experience_id),
            phase="depth",
            guidance_override=depth.guidance,
            reason=reason,
            target_experience_id=experience.experience_id,
        )

    @staticmethod
    def _order_candidates(candidates: list[HarnessExperience], depth: DepthConfig) -> list[HarnessExperience]:
        """Rank depth candidates per ``depth.order``, with the ledger index as the last tiebreaker."""
        ledger_index = {exp.experience_id: index for index, exp in enumerate(candidates)}
        if depth.order == "most_tasks_first":
            return sorted(candidates, key=lambda e: (-len(e.responsibilities), ledger_index[e.experience_id]))
        if depth.order == "priority_types":
            priority_types = depth.priority_types or ()
            def rank(experience: HarnessExperience) -> int:
                return priority_types.index(experience.experience_type) \
                    if experience.experience_type in priority_types else len(priority_types)
            return sorted(candidates,
                          key=lambda e: (rank(e), -len(e.responsibilities), ledger_index[e.experience_id]))
        return list(candidates)  # order_found: already in ledger order

    # ==========================================================================
    # Steps 5-7: milestones, finish reason and turn tracking
    # ==========================================================================

    def _close(self, reason: PlannerReason) -> NextDirective:
        return NextDirective(
            action="CLOSE",
            ask_mode=self._flow.closing.ask_mode,
            target=CurrentTarget(kind="closing"),
            base_text=self._flow.closing.text,
            phase="closing",
            reason=reason,
        )

    def _apply_directive(self, state: HarnessSessionState, directive: NextDirective) -> PlanResult:
        is_close = directive.action == "CLOSE"

        state.turn_tracking.phase = directive.phase
        previous_target = state.turn_tracking.current_target
        state.turn_tracking.current_target = directive.target
        if previous_target is not None and directive.target is not None \
                and previous_target.kind == directive.target.kind and previous_target.id == directive.target.id:
            state.turn_tracking.attempts_on_current_target += 1
        else:
            state.turn_tracking.attempts_on_current_target = 0
        if directive.target is not None and directive.target.id in self._flow.topic_ids:
            state.turn_tracking.active_topic_index = self._flow.topic_ids.index(directive.target.id)
        if not is_close:
            state.turn_tracking.questions_used += 1

        return PlanResult(
            directive=directive,
            experiences_to_link=self._experiences_to_link(state, is_close=is_close),
            finish_reason=self._finish_reason(directive) if is_close else None,
        )

    def _experiences_to_link(self, state: HarnessSessionState, *, is_close: bool) -> list[str]:
        """
        Which experiences the orchestrator should run the skill linker on.

        Unlinked rather than "newly complete" so a linking failure is retried on the next turn.
        """
        trigger = self._flow.milestones.link_skills.trigger
        if trigger == "never":
            return []
        if is_close:
            # Last chance: everything still unlinked goes, finished or not.
            return [exp.experience_id for exp in state.experiences if not exp.skills_linked]
        if trigger == "on_interview_end":
            return []
        return [exp.experience_id for exp in state.experiences if exp.status == "COMPLETE" and not exp.skills_linked]

    @staticmethod
    def _finish_reason(directive: NextDirective) -> FinishReason:
        if directive.reason == "budget_reached":
            return "budget_reached"
        if directive.reason == "user_requested_stop":
            return "user_requested_stop"
        return "all_goals_met"

    # ==========================================================================
    # Small lookups
    # ==========================================================================

    def _active_depth(self) -> DepthConfig | None:
        return self._flow.depth if self._flow.depth_active else None

    def _active_topic_id(self, state: HarnessSessionState) -> str | None:
        index = state.turn_tracking.active_topic_index
        topics = self._flow.topics
        return topics[index].id if 0 <= index < len(topics) else None

    def _topic_by_id(self, topic_id: str | None) -> TopicConfig | None:
        return next((topic for topic in self._flow.topics if topic.id == topic_id), None)

    def _topic_ids_by_experience_type(self) -> dict[str, list[str]]:
        mapping: dict[str, list[str]] = {}
        for topic in self._flow.topics:
            for experience_type in topic.covers:
                mapping.setdefault(experience_type, []).append(topic.id)
        return mapping


def _complete(experience: HarnessExperience, ended_by: DepthEndedBy) -> None:
    experience.status = "COMPLETE"
    experience.depth_ended_by = ended_by


def _join_text(intro: str | None, question: str | None) -> str:
    return "\n\n".join(part for part in (intro, question) if part)
