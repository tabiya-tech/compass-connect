"""
Reading the threshold file and deciding whether a run passes.

The bundled checker (``evaluation_tests/check_metrics_thresholds.py``) reads the golden-transcript
metrics, which are a different shape entirely, so it has nothing to reuse here. What is kept common
is the behaviour: ``min``/``max`` limits, a non-zero exit on failure, and a line per failure saying
which metric missed and by how much.
"""
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

THRESHOLDS_PATH = Path(__file__).parent / "thresholds.yaml"

DEFAULT_PROFILE = "harness_lite"

TOLERANCE = 1e-9
"""
How far past a limit a value may be and still pass.

Means are sums of floats divided by a count, so a run that lands exactly on its limit can come out a
fraction below it: the mean of 0.95 and 0.85 is 0.8999999999999999, not 0.9. Without this, a metric
would fail for a reason nobody could see in the report.
"""


class Limit(BaseModel):
    """What one metric must stay within. Both ends are optional; neither means "report only"."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    min: float | None = None
    max: float | None = None

    @property
    def is_reported_only(self) -> bool:
        """``True`` when the metric is in the report but cannot fail a run."""
        return self.min is None and self.max is None


class ThresholdProfile(BaseModel):
    """The limits one flow is held to, and why they are what they are."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    rationale: str = ""
    metrics: dict[str, Limit] = Field(default_factory=dict)


@dataclass(frozen=True)
class Failure:
    """One metric that missed its limit."""
    metric: str
    value: float
    limit: Limit

    def __str__(self) -> str:
        bound = f"min {self.limit.min}" if self.limit.min is not None else f"max {self.limit.max}"
        return f"{self.metric} = {self.value:.3f}, {bound}"


def load_profile(name: str = DEFAULT_PROFILE, *, path: Path = THRESHOLDS_PATH) -> ThresholdProfile:
    """
    The limits named ``name``.

    :raises ValueError: when the file has no such profile, so a typo fails instead of silently
        checking a run against no limits at all.
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if name not in data:
        raise ValueError(f"no threshold profile '{name}' in {path}; available: {sorted(data)}")
    return ThresholdProfile.model_validate(data[name])


def failures(values: dict[str, float], profile: ThresholdProfile) -> list[Failure]:
    """
    Every metric of ``values`` that misses its limit, in the order the profile lists them.

    A metric the profile names but the run did not produce is not a failure here: it means the
    metric was renamed or removed, which :func:`missing_metrics` reports separately and more clearly.
    """
    return [Failure(metric=metric, value=values[metric], limit=limit)
            for metric, limit in profile.metrics.items()
            if metric in values and _misses(values[metric], limit)]


def missing_metrics(values: dict[str, float], profile: ThresholdProfile) -> list[str]:
    """Metrics the profile sets a limit on that the run did not produce. A sign the two have drifted apart."""
    return [metric for metric in profile.metrics if metric not in values]


def _misses(value: float, limit: Limit) -> bool:
    if limit.min is not None and value < limit.min - TOLERANCE:
        return True
    return limit.max is not None and value > limit.max + TOLERANCE
