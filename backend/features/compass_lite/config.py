import math
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from features.compass_lite.types import CLASSIC_VARIANT, AssignmentUnit, VariantKey, Weight


class CompassExperimentConfig(BaseModel):
    """
    The `config` of the `compass_lite` entry in BACKEND_FEATURES.

    Example (half the users get classic, a quarter each of two grid variants):
        {"unit": "user", "variants": {"CLASSIC": 0.5, "grid_s3_b_d3": 0.25, "grid_s3_b_d6": 0.25}}
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: AssignmentUnit = AssignmentUnit.USER
    """Assign a bucket per user (kept on every device) or per session (each new conversation is assigned again)."""

    variants: Annotated[dict[VariantKey, Weight], Field(min_length=2)]
    """
    The buckets and the share of users each gets. The shares must add up to 1, and CLASSIC must be one of them.
    Changing a share only affects users who have no bucket yet: assigned users keep theirs (sticky bucketing).
    """

    coverage: Weight = 1.0
    """The share of users in the experiment at all. The rest get classic and are not stored."""

    bucket_version: Annotated[int, Field(strict=True, ge=0)] = 0
    """Raise it to drop all stored buckets and assign everyone again, e.g. after changing the buckets themselves."""

    @model_validator(mode="after")
    def _check_variants(self) -> Self:
        if CLASSIC_VARIANT not in self.variants:
            raise ValueError(f"variants must include the control bucket {CLASSIC_VARIANT}")
        if not math.isclose(sum(self.variants.values()), 1, abs_tol=1e-6):
            # GrowthBook would silently fall back to an even split, so fail on startup instead
            raise ValueError("the variant shares must add up to 1")
        return self

    @property
    def ordered_variants(self) -> list[tuple[VariantKey, Weight]]:
        """The variants with CLASSIC first: GrowthBook returns the first variation to users outside the coverage."""
        return sorted(self.variants.items(), key=lambda item: item[0] != CLASSIC_VARIANT)
