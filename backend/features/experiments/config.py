"""The configuration of the experiments feature, the `config` of its `BACKEND_FEATURES` entry."""

import math
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from features.experiments.types import AssignmentUnit, ExperimentKey, VariantKey, Weight


class Targeting(BaseModel):
    """Limits an experiment to some users. Users who do not match get the default variant."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signed_up_after: AwareDatetime | None = None
    """Only users who signed up at or after this time take part. Must include a timezone."""


class ExperimentConfig(BaseModel):
    """One experiment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: Annotated[bool, Field(strict=True)] = True
    """When false, everyone gets the default variant."""

    unit: AssignmentUnit = AssignmentUnit.USER

    default_variant: VariantKey
    """What users get when the experiment is off, does not target them, or assignment fails."""

    variants: Annotated[dict[VariantKey, Weight], Field(min_length=2)]
    """Variant key to the share of users it gets. Shares must add up to 1."""

    bucket_version: Annotated[int, Field(strict=True, ge=0)] = 0
    """Raise it to assign everyone again."""

    targeting: Targeting = Targeting()

    @model_validator(mode="after")
    def _validate_variants(self) -> Self:
        if self.default_variant not in self.variants:
            raise ValueError(f"default_variant {self.default_variant!r} is not one of the variants")
        total = sum(self.variants.values())
        # Float sums are rarely exactly 1 (0.6 + 0.3 + 0.1 == 0.9999999999999999), so allow a rounding error.
        if not math.isclose(total, 1.0, abs_tol=1e-6):
            raise ValueError(f"variant shares must add up to 1, got {total}")
        return self


class ExperimentsConfig(BaseModel):
    """All experiments, by key."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    experiments: dict[ExperimentKey, ExperimentConfig] = {}
