"""
Assigns users to arms of the configured A/B tests with the GrowthBook SDK.

GrowthBook runs fully in process: the A/B tests are built from our config, with no GrowthBook server, client key
or network call. It hashes the user (or session) id to pick an arm by the configured shares, and the sticky bucket
service keeps assigned users in their arm.

Everything that turns our config and attributes into GrowthBook's shapes is in this file.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from growthbook import AbstractAsyncStickyBucketService, Experiment, GrowthBookClient, Options, Result, UserContext
from growthbook.common_types import AsyncTrackingCallback, VariationMeta

from app.ab_testing.config import ABTestConfig, ABTestsConfig, Targeting
from app.ab_testing.service import IABTestingService
from app.ab_testing.types import ABTestAttributes, ABTestKey, ArmKey, Assignment, AssignmentUnit, Exposure, \
    ExposureRecorder

logger = logging.getLogger(__name__)

SIGNED_UP_AT_ATTRIBUTE = "signed_up_at"
"""The GrowthBook attribute for the signup time. Both the attributes and the targeting condition use it."""


def hash_attribute(unit: AssignmentUnit) -> str:
    """:return: the GrowthBook attribute hashed for the unit, and the one sticky buckets are stored by."""
    return f"{unit.value}_id"


def to_unix_seconds(moment: datetime) -> float:
    """
    GrowthBook compares strings as text, so times are passed to it as unix seconds, keeping fractions of a second.
    A naive datetime is read as UTC (Mongo returns naive UTC datetimes).
    """
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def to_growthbook_attributes(attributes: ABTestAttributes) -> dict[str, str | float]:
    """
    :return: the attributes in the shape GrowthBook reads. Unknown values are left out: GrowthBook does not put a
             user in an A/B test hashed on a missing attribute, and targeting rules on a missing one do not match.
    """
    growthbook_attributes: dict[str, str | float] = {hash_attribute(AssignmentUnit.USER): attributes.user_id}
    if attributes.session_id is not None:
        growthbook_attributes[hash_attribute(AssignmentUnit.SESSION)] = str(attributes.session_id)
    if attributes.signed_up_at is not None:
        growthbook_attributes[SIGNED_UP_AT_ATTRIBUTE] = to_unix_seconds(attributes.signed_up_at)
    return growthbook_attributes


def to_growthbook_condition(targeting: Targeting) -> dict[str, dict[str, float]] | None:
    """
    :return: the GrowthBook condition (a Mongo-like query on the user's attributes), or None when there is no
             targeting.
    """
    if targeting.signed_up_after is None:
        return None
    return {SIGNED_UP_AT_ATTRIBUTE: {"$gte": to_unix_seconds(targeting.signed_up_after)}}


def to_exposure(ab_test_key: ABTestKey, ab_test: ABTestConfig, arm: ArmKey,
                growthbook_attributes: dict[str, Any]) -> Exposure:
    """:return: the exposure GrowthBook reported, from the attributes it assigned the arm with."""
    session_id = growthbook_attributes.get(hash_attribute(AssignmentUnit.SESSION))
    return Exposure(
        ab_test_key=ab_test_key,
        arm=arm,
        bucket_version=ab_test.bucket_version,
        unit=ab_test.unit,
        user_id=growthbook_attributes[hash_attribute(AssignmentUnit.USER)],
        session_id=int(session_id) if ab_test.unit == AssignmentUnit.SESSION and session_id is not None else None)


def to_exposure_callback(config: ABTestsConfig, record_exposure: ExposureRecorder) -> AsyncTrackingCallback:
    """:return: GrowthBook's exposure callback (`on_experiment_viewed`), recording each exposure it reports."""

    # GrowthBook calls it by keyword, with these parameter names
    async def _on_experiment_viewed(*, experiment: Experiment[Any], result: Result[Any],
                                    user_context: UserContext) -> None:
        await record_exposure(
            to_exposure(experiment.key, config[experiment.key], result.value, user_context.attributes))

    return _on_experiment_viewed


def build_growthbook_experiment(key: ABTestKey, config: ABTestConfig) -> Experiment[ArmKey]:
    """
    :return: the GrowthBook experiment (its name for an A/B test) for the config. The default arm comes first,
             because GrowthBook gives users who do not take part the first arm.
    """
    arms = sorted(config.arms.items(), key=lambda arm: arm[0] != config.default_arm)
    return Experiment(
        key=key,
        variations=[arm for arm, _ in arms],
        weights=[weight for _, weight in arms],
        # sticky bucketing stores and finds arms by these keys
        meta=[VariationMeta(key=arm) for arm, _ in arms],
        condition=to_growthbook_condition(config.targeting),
        hashAttribute=hash_attribute(config.unit),
        hashVersion=2,  # GrowthBook's current hashing algorithm; 1 is only for old experiments
        bucketVersion=config.bucket_version)


class GrowthBookABTestingService(IABTestingService):
    """Assigns arms with GrowthBook. Create once on startup with `create`, and close on shutdown."""

    def __init__(self, config: ABTestsConfig, client: GrowthBookClient) -> None:
        self._config = config
        self._client = client
        self._growthbook_experiments = {key: build_growthbook_experiment(key, ab_test)
                                        for key, ab_test in config.items()}

    @classmethod
    async def create(cls, config: ABTestsConfig, sticky_bucket_service: AbstractAsyncStickyBucketService,
                     record_exposure: ExposureRecorder | None = None) -> "GrowthBookABTestingService":
        """
        :param record_exposure: Called each time a user is assigned an arm of an A/B test they take part in, in the
            background: it does not delay the assignment, and its errors are logged by GrowthBook.
        :return: a started service.
        """
        # no client_key: GrowthBook does not fetch anything, it only evaluates the A/B tests we give it
        client = GrowthBookClient(Options(api_host=None, client_key=None, sticky_bucket_service=sticky_bucket_service,
                                          on_experiment_viewed=(to_exposure_callback(config, record_exposure)
                                                                if record_exposure else None)))
        # the client needs features loaded before it evaluates; ours are all defined in code
        await client.set_features({})
        return cls(config, client)

    async def get_arm(self, ab_test_key: ABTestKey, attributes: ABTestAttributes, *,
                      fallback_arm: ArmKey) -> Assignment:
        config = self._config.get(ab_test_key)
        if config is None:
            logger.warning("A/B test %r is not configured, using the fallback arm %r",
                           ab_test_key, fallback_arm)
            return Assignment.not_in_ab_test(ab_test_key, fallback_arm)
        if not config.enabled:
            return Assignment.not_in_ab_test(ab_test_key, config.default_arm)

        try:
            result: Result[ArmKey] = await self._client.run(self._growthbook_experiments[ab_test_key],
                                                            UserContext(attributes=to_growthbook_attributes(attributes)))
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the user gets the default arm for this request, and we try again on the next one
            logger.warning("Failed to assign an arm of A/B test %r: %s", ab_test_key, e)
            return Assignment.not_in_ab_test(ab_test_key, config.default_arm)

        return Assignment(ab_test_key=ab_test_key, arm=result.value, in_ab_test=result.inExperiment,
                          sticky=result.stickyBucketUsed)

    async def get_assignments(self, attributes: ABTestAttributes) -> dict[ABTestKey, Assignment]:
        return {key: await self.get_arm(key, attributes, fallback_arm=config.default_arm)
                for key, config in self._config.items()}

    async def close(self) -> None:
        """Wait for pending sticky bucket writes, then release the client."""
        await self._client.close()
