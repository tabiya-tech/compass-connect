from enum import StrEnum
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

VariantKey = Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Za-z0-9_]+$", min_length=1, max_length=64)]
"""The name of a bucket, e.g. "CLASSIC" or "grid_s3_b_d3". It is stored on the user and tagged on traces."""

Weight = Annotated[float, Field(strict=True, ge=0, le=1)]
"""The share of users that get a bucket, between 0 and 1."""

COMPASS_EXPERIENCE_EXPERIMENT_KEY: Final[str] = "compass_experience"
"""The GrowthBook experiment key, the key in `user_preferences.experiments`, and the Sentry/Langfuse tag name."""

CLASSIC_VARIANT: Final[VariantKey] = "CLASSIC"
"""The control bucket: the current Compass conversation. Users outside the experiment get it too."""


class AssignmentUnit(StrEnum):
    """What a bucket is assigned to: a user keeps theirs on every device, a session gets its own."""

    USER = "user"
    SESSION = "session"

    @property
    def hash_attribute(self) -> str:
        """The GrowthBook attribute that is hashed to pick the bucket."""
        return f"{self.value}_id"


class CompassExperienceAssignment(BaseModel):
    """The bucket a user (or session) is in."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    variant: VariantKey
    """The bucket."""

    in_experiment: bool
    """False when the feature is disabled, assignment failed, or the user is outside `coverage` (they get classic)."""

    sticky: bool
    """True when the bucket was assigned earlier and kept, rather than picked on this request."""

    @property
    def is_classic(self) -> bool:
        """True when the user gets the current Compass conversation."""
        return self.variant == CLASSIC_VARIANT


NOT_IN_EXPERIMENT: Final[CompassExperienceAssignment] = CompassExperienceAssignment(
    variant=CLASSIC_VARIANT, in_experiment=False, sticky=False)
