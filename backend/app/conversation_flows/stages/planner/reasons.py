"""The trace tags the planner stamps on a directive, so a directive stream can be read, diffed and replayed."""
from typing import Literal, get_args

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
