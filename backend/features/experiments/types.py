"""Types callers of the experimentation framework use, and types shared between files in this folder."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_KEY_CONSTRAINTS = StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_]+$", min_length=1, max_length=64)

ExperimentKey = Annotated[str, _KEY_CONSTRAINTS]
"""The key of an experiment, e.g. "compass_experience"."""

VariantKey = Annotated[str, _KEY_CONSTRAINTS]
"""The key of a variant of an experiment, e.g. "CLASSIC"."""

Weight = Annotated[float, Field(strict=True, ge=0, le=1)]
"""The share of users a variant gets, from 0 to 1."""


class AssignmentUnit(StrEnum):
    """What a variant is assigned to and kept for."""

    USER = "user"
    """The same variant in every conversation of the user."""

    SESSION = "session"
    """A variant per conversation session, so a user can get different variants in different sessions."""


class ExperimentAttributes(BaseModel):
    """What the framework knows about the user when assigning a variant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    user_id: str
    """Identifies the user when the experiment's unit is `user`."""

    session_id: int | None
    """Identifies the session when the experiment's unit is `session`. When None, the user is not in session-unit
    experiments and gets their default variant."""

    signed_up_at: datetime | None
    """When the user signed up, used by targeting rules. None if unknown."""


class Assignment(BaseModel):
    """The variant of an experiment a user gets."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiment_key: ExperimentKey

    variant: VariantKey

    in_experiment: bool
    """False when the user got the default variant without taking part: the experiment is off, unknown, does not
    target them, or assignment failed. Such users must be left out of the experiment's analysis."""

    sticky: bool
    """True when the variant comes from the stored assignment rather than a new one."""

    @classmethod
    def not_in_experiment(cls, experiment_key: ExperimentKey, variant: VariantKey) -> "Assignment":
        """:return: the given variant, without the user taking part in the experiment."""
        return cls(experiment_key=experiment_key, variant=variant, in_experiment=False, sticky=False)
