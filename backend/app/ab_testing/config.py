"""
The A/B tests of the deployment, from the BACKEND_AB_TESTS environment variable: a JSON object of A/B test key to its
config (see README.md). Unset or empty, there are no A/B tests: everyone gets the fallback arm, and GrowthBook is not
loaded.
"""

import json
import math
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from app.ab_testing.types import ABTestKey, ArmKey, AssignmentUnit, Share

AB_TESTS_CONFIG_ENV_VAR = "BACKEND_AB_TESTS"


class Targeting(BaseModel):
    """Limits an A/B test to some users. Users who do not match get the default arm."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signed_up_after: AwareDatetime | None = None
    """Only users who signed up at or after this time take part. Must include a timezone."""


class ABTestConfig(BaseModel):
    """One A/B test."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: Annotated[bool, Field(strict=True)] = True
    """When false, everyone gets the default arm."""

    unit: AssignmentUnit = AssignmentUnit.USER

    default_arm: ArmKey
    """What users get when the A/B test is off, does not target them, or assignment fails."""

    arms: Annotated[dict[ArmKey, Share], Field(min_length=2)]
    """Arm key to the share of users it gets. Shares must add up to 1."""

    bucket_version: Annotated[int, Field(strict=True, ge=0)] = 0
    """Raise it to assign everyone again."""

    targeting: Targeting = Targeting()

    @model_validator(mode="after")
    def _validate_arms(self) -> Self:
        if self.default_arm not in self.arms:
            raise ValueError(f"default_arm {self.default_arm!r} is not one of the arms")
        total = sum(self.arms.values())
        # Float sums are rarely exactly 1 (0.6 + 0.3 + 0.1 == 0.9999999999999999), so allow a rounding error.
        if not math.isclose(total, 1.0, abs_tol=1e-6):
            raise ValueError(f"arm shares must add up to 1, got {total}")
        return self


ABTestsConfig = dict[ABTestKey, ABTestConfig]
"""All A/B tests, by key."""

_AB_TESTS_CONFIG_ADAPTER: TypeAdapter[ABTestsConfig] = TypeAdapter(ABTestsConfig)


def parse_ab_tests_config(raw: str | None) -> ABTestsConfig:
    """
    Build the A/B tests from the environment variable.

    :param raw: the value of BACKEND_AB_TESTS
    :raises ValueError: if the value is not valid JSON, or not valid A/B tests. The backend does not start with A/B
        tests it cannot run as configured, rather than running a wrong split.
    """
    if raw is None or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError(f"{AB_TESTS_CONFIG_ENV_VAR} is not valid JSON: {e}") from e
    return _AB_TESTS_CONFIG_ADAPTER.validate_python(data)
