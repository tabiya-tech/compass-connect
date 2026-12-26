from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ABTestArmExposures(BaseModel):
    """One arm of an A/B test, and how many users were exposed to it."""

    model_config = ConfigDict(extra="forbid")

    arm: str
    exposed_users: int
    """
    exposed_users - the users exposed to this arm. In a session-based A/B test, a user exposed to several arms (one per
    session) counts in each of them
    """


class ABTestExposures(BaseModel):
    """An A/B test that users were exposed to, with its arms, in its latest bucket version."""

    model_config = ConfigDict(extra="forbid")

    ab_test_key: str
    bucket_version: int
    """
    bucket_version - raising it assigns everyone again, so only the latest one's exposures are counted
    """
    unit: Literal["user", "session"]
    arms: list[ABTestArmExposures]


class ABTestsResponse(BaseModel):
    """The A/B tests users were exposed to."""

    model_config = ConfigDict(extra="forbid")

    ab_tests: list[ABTestExposures]


class ABTestArmFilter(BaseModel):
    """Limits an analytics result to the users exposed to one arm of an A/B test, from their first exposure."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ab_test_key: str = Field(min_length=1)
    arm: str = Field(min_length=1)
