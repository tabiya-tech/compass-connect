"""
POC: assigns users to a bucket of the Compass experience experiment with the GrowthBook SDK.

GrowthBook runs fully in process here: the experiment is built from our own config, there is no GrowthBook server,
account or network call. It hashes the user (or session) id to pick a bucket by the configured shares, and the
sticky bucket service keeps assigned users in their bucket.
"""

from growthbook import AbstractAsyncStickyBucketService, Experiment, GrowthBookClient, Options, Result, UserContext
from growthbook.common_types import VariationMeta

from features.compass_lite.config import CompassExperimentConfig
from features.compass_lite.types import COMPASS_EXPERIENCE_EXPERIMENT_KEY, CompassExperienceAssignment, VariantKey

_HASH_VERSION = 2
"""GrowthBook's current hashing algorithm (version 1 is kept for old experiments only)."""


def build_experiment(config: CompassExperimentConfig) -> Experiment[VariantKey]:
    """
    :return: the GrowthBook experiment for the config.
    """
    variants = config.ordered_variants
    return Experiment(
        key=COMPASS_EXPERIENCE_EXPERIMENT_KEY,
        variations=[key for key, _ in variants],
        weights=[weight for _, weight in variants],
        # sticky bucketing stores and finds buckets by these keys
        meta=[VariationMeta(key=key) for key, _ in variants],
        coverage=config.coverage,
        hashAttribute=config.unit.hash_attribute,
        hashVersion=_HASH_VERSION,
        bucketVersion=config.bucket_version)


class CompassExperimentService:
    """Assigns buckets of the Compass experience experiment. Create once on startup, and close on shutdown."""

    def __init__(self, config: CompassExperimentConfig, sticky_bucket_service: AbstractAsyncStickyBucketService):
        self._experiment = build_experiment(config)
        # no client_key: GrowthBook does not fetch anything, it only evaluates the experiment we give it
        self._client = GrowthBookClient(Options(api_host=None, client_key=None,
                                                sticky_bucket_service=sticky_bucket_service))

    async def start(self) -> None:
        """Prepare the client. We define the experiment in code, so it has no remote features to load."""
        await self._client.set_features({})

    async def assign(self, *, user_id: str, session_id: int) -> CompassExperienceAssignment:
        """
        :return: the bucket of the user (or session, depending on the configured unit).
        """
        user_context = UserContext(attributes={"user_id": user_id, "session_id": str(session_id)})
        result: Result[VariantKey] = await self._client.run(self._experiment, user_context)
        return CompassExperienceAssignment(variant=result.value, in_experiment=result.inExperiment,
                                           sticky=result.stickyBucketUsed)

    async def close(self) -> None:
        """Wait for pending sticky bucket writes, then release the client."""
        await self._client.close()


_service: CompassExperimentService | None = None


def set_compass_experiment_service(service: CompassExperimentService | None) -> None:
    """Set by the compass_lite feature on startup, and cleared on tear down."""
    global _service  # pylint: disable=global-statement
    _service = service


def get_compass_experiment_service() -> CompassExperimentService | None:
    """
    :return: the service, or None when the compass_lite feature is not enabled (everyone gets classic).
    """
    return _service
