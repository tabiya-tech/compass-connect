"""Types callers of A/B testing use, and types shared between files in this folder."""

from collections.abc import Awaitable, Callable
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_KEY_PATTERN = r"^[A-Za-z0-9_]+$"

ABTestKey = Annotated[str, StringConstraints(strict=True, pattern=_KEY_PATTERN, min_length=1, max_length=24)]
"""
The key of an A/B test, e.g. "compass_experience". At most 24 characters: errors are tagged with it in Sentry as
`ab_test.<key>`, and Sentry tag keys are at most 32 characters.
"""

ArmKey = Annotated[str, StringConstraints(strict=True, pattern=_KEY_PATTERN, min_length=1, max_length=64)]
"""The key of an arm of an A/B test, e.g. "CLASSIC"."""

Share = Annotated[float, Field(strict=True, ge=0, le=1)]
"""The share of users an arm gets, from 0 to 1."""


class AssignmentUnit(StrEnum):
    """What an arm is assigned to and kept for."""

    USER = "user"
    """The same arm in every conversation of the user."""

    SESSION = "session"
    """An arm per conversation session, so a user can get different arms in different sessions."""


class ABTestAttributes(BaseModel):
    """What A/B testing knows about the user when assigning an arm."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str
    """Identifies the user when the A/B test's unit is `user`."""

    session_id: int | None
    """Identifies the session when the A/B test's unit is `session`. When None, the user is not in session-unit
    A/B tests and gets their default arm."""

    signed_up_at: datetime | None
    """When the user signed up, used by targeting rules. None if unknown."""


class Assignment(BaseModel):
    """The arm of an A/B test a user gets."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ab_test_key: ABTestKey

    arm: ArmKey

    in_ab_test: bool
    """False when the user got the default arm without taking part: the A/B test is off, unknown, does not target
    them, or assignment failed. Such users must be left out of the A/B test's analysis."""

    sticky: bool
    """True when the arm comes from the stored assignment rather than a new one."""

    @classmethod
    def not_in_ab_test(cls, ab_test_key: ABTestKey, arm: ArmKey) -> "Assignment":
        """:return: the given arm, without the user taking part in the A/B test."""
        return cls(ab_test_key=ab_test_key, arm=arm, in_ab_test=False, sticky=False)


class Exposure(BaseModel):
    """A user (or session) taking part in an A/B test, in the arm they got."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ab_test_key: ABTestKey

    arm: ArmKey

    bucket_version: int
    """The A/B test's bucket version: a new one assigns everyone again, so it is a new exposure."""

    unit: AssignmentUnit

    user_id: str

    session_id: int | None
    """The session, for A/B tests whose unit is `session`. None for those whose unit is `user`."""


ExposureRecorder = Callable[[Exposure], Awaitable[None]]
"""Records an exposure. Called for every assignment of a user in an A/B test, so it must ignore repeats."""
