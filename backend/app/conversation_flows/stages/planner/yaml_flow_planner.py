""":class:`YamlFlowPlanner`: runs the planner steps of a turn in order."""
from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import FlowConfig
from app.conversation_flows.stages.planner.apply import apply_directive
from app.conversation_flows.stages.planner.cascade import check_hard_stops, priority_cascade
from app.conversation_flows.stages.planner.diff import compute_diff
from app.conversation_flows.stages.planner.directives import join_text
from app.conversation_flows.stages.planner.settle import settle_previous_target
from app.conversation_flows.state import (
    CurrentTarget,
    ExtractionResult,
    ConversationFlowState,
    NextDirective,
    PlanResult,
)


class YamlFlowPlanner:
    """A :class:`~app.conversation_flows.protocols.FlowPlanner` driven entirely by a pinned flow bundle."""

    def __init__(self, bundle: FlowBundle) -> None:
        self._bundle = bundle
        self._flow: FlowConfig = bundle.flow.config

    def plan_opener(self, state: ConversationFlowState) -> NextDirective:
        """The first move of the session (spec section 5.2). Does not use the question budget."""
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
                base_text=join_text(opener.intro, first_topic.question),
                phase="opener",
                reason="opener",
            )

        state.turn_tracking.current_target = None
        return NextDirective(
            action="ASK_BREADTH" if self._flow.breadth_active else "ASK_TOPIC",
            ask_mode=opener.ask_mode,
            target=None,
            base_text=join_text(opener.intro, opener.question),
            phase="opener",
            reason="opener",
        )

    def plan_turn(self,
                  *,
                  state_before: ConversationFlowState,
                  state_after: ConversationFlowState,
                  extraction: ExtractionResult,
                  user_message: str) -> PlanResult:
        """Decide the next move (spec section 5.3). ``state_after`` is updated in place."""
        diff = compute_diff(state_before, state_after, flow=self._flow, tool_calls=extraction.tool_calls)
        settle_previous_target(state_before, state_after, diff, user_message, flow=self._flow)

        directive = check_hard_stops(state_after, extraction, self._flow) \
            or priority_cascade(state_after, extraction, diff, self._flow)

        return apply_directive(state_after, directive, self._flow, experiences_merged=diff.experiences_merged)
