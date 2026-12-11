"""
Assigns users to variants of the configured experiments with the GrowthBook SDK.

GrowthBook runs fully in process: the experiments are built from our config, with no GrowthBook server, client key
or network call. It hashes the user (or session) id to pick a variant by the configured shares, and the sticky bucket
service keeps assigned users in their variant.

Everything that turns our config and attributes into GrowthBook's shapes is in this file.
"""

import logging
from datetime import datetime, timezone

from growthbook import AbstractAsyncStickyBucketService, Experiment, GrowthBookClient, Options, Result, UserContext
from growthbook.common_types import VariationMeta

from features.experiments.config import ExperimentConfig, ExperimentsConfig, Targeting
from features.experiments.service import IExperimentService
from features.experiments.types import Assignment, AssignmentUnit, ExperimentAttributes, ExperimentKey, VariantKey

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


def to_growthbook_attributes(attributes: ExperimentAttributes) -> dict[str, str | float]:
    """
    :return: the attributes in the shape GrowthBook reads. Unknown values are left out: GrowthBook does not put a
             user in an experiment hashed on a missing attribute, and targeting rules on a missing one do not match.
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


def build_experiment(key: ExperimentKey, config: ExperimentConfig) -> Experiment[VariantKey]:
    """
    :return: the GrowthBook experiment for the config. The default variant comes first, because GrowthBook gives
             users who do not take part the first variant.
    """
    variants = sorted(config.variants.items(), key=lambda variant: variant[0] != config.default_variant)
    return Experiment(
        key=key,
        variations=[variant for variant, _ in variants],
        weights=[weight for _, weight in variants],
        # sticky bucketing stores and finds variants by these keys
        meta=[VariationMeta(key=variant) for variant, _ in variants],
        condition=to_growthbook_condition(config.targeting),
        hashAttribute=hash_attribute(config.unit),
        hashVersion=2,  # GrowthBook's current hashing algorithm; 1 is only for old experiments
        bucketVersion=config.bucket_version)


class GrowthBookExperimentService(IExperimentService):
    """Assigns variants with GrowthBook. Create once on startup with `create`, and close on shutdown."""

    def __init__(self, config: ExperimentsConfig, client: GrowthBookClient) -> None:
        self._config = config
        self._client = client
        self._experiments = {key: build_experiment(key, experiment) for key, experiment in config.experiments.items()}

    @classmethod
    async def create(cls, config: ExperimentsConfig,
                     sticky_bucket_service: AbstractAsyncStickyBucketService) -> "GrowthBookExperimentService":
        """:return: a started service."""
        # no client_key: GrowthBook does not fetch anything, it only evaluates the experiments we give it
        client = GrowthBookClient(Options(api_host=None, client_key=None, sticky_bucket_service=sticky_bucket_service))
        # the client needs features loaded before it evaluates; ours are all defined in code
        await client.set_features({})
        return cls(config, client)

    async def get_variant(self, experiment_key: ExperimentKey, attributes: ExperimentAttributes, *,
                          fallback_variant: VariantKey) -> Assignment:
        config = self._config.experiments.get(experiment_key)
        if config is None:
            logger.warning("Experiment %r is not configured, using the fallback variant %r",
                           experiment_key, fallback_variant)
            return Assignment.not_in_experiment(experiment_key, fallback_variant)
        if not config.enabled:
            return Assignment.not_in_experiment(experiment_key, config.default_variant)

        try:
            result: Result[VariantKey] = await self._client.run(
                self._experiments[experiment_key], UserContext(attributes=to_growthbook_attributes(attributes)))
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the user gets the default variant for this request, and we try again on the next one
            logger.warning("Failed to assign a variant of experiment %r: %s", experiment_key, e)
            return Assignment.not_in_experiment(experiment_key, config.default_variant)

        return Assignment(experiment_key=experiment_key, variant=result.value, in_experiment=result.inExperiment,
                          sticky=result.stickyBucketUsed)

    async def get_assignments(self, attributes: ExperimentAttributes) -> dict[ExperimentKey, Assignment]:
        return {key: await self.get_variant(key, attributes, fallback_variant=config.default_variant)
                for key, config in self._config.experiments.items()}

    async def close(self) -> None:
        """Wait for pending sticky bucket writes, then release the client."""
        await self._client.close()
