"""
The interface backend code uses to get the variant of an experiment, and the accessor for the running service.

Nothing here imports GrowthBook: when the feature is off, callers get the no-op service and GrowthBook is never
loaded. The GrowthBook implementation is in `growthbook_service.py`, which only the feature imports.
"""

from abc import ABC, abstractmethod

from features.experiments.types import Assignment, ExperimentAttributes, ExperimentKey, VariantKey


class IExperimentService(ABC):
    """Tells backend code which variant of an experiment a user gets."""

    @abstractmethod
    async def get_variant(self, experiment_key: ExperimentKey, attributes: ExperimentAttributes, *,
                          fallback_variant: VariantKey) -> Assignment:
        """
        Never raises: on any problem the user gets a default variant, outside the experiment.

        :param experiment_key: The experiment, as configured.
        :param attributes: The user the variant is for.
        :param fallback_variant: What the user gets when the experiment is not configured (or the feature is off).
                                 When it is configured, its `default_variant` is used instead.
        :return: the user's variant, and whether they take part in the experiment.
        """
        raise NotImplementedError

    @abstractmethod
    async def get_assignments(self, attributes: ExperimentAttributes) -> dict[ExperimentKey, Assignment]:
        """
        Never raises. Used to tell the frontend the user's variants, so it can render each one.

        :param attributes: The user the variants are for.
        :return: the user's assignment in every configured experiment, by experiment key.
        """
        raise NotImplementedError

    async def close(self) -> None:
        """Release resources. Called on shutdown."""


class NoOpExperimentService(IExperimentService):
    """Used when the experiments feature is off: everyone gets the fallback variant."""

    async def get_variant(self, experiment_key: ExperimentKey, attributes: ExperimentAttributes, *,
                          fallback_variant: VariantKey) -> Assignment:
        return Assignment.not_in_experiment(experiment_key, fallback_variant)

    async def get_assignments(self, attributes: ExperimentAttributes) -> dict[ExperimentKey, Assignment]:
        return {}


_service: IExperimentService = NoOpExperimentService()


def set_experiment_service(service: IExperimentService) -> None:
    """Set by the experiments feature on startup, and reset to the no-op on tear down."""
    global _service  # pylint: disable=global-statement
    _service = service


def get_experiment_service() -> IExperimentService:
    """:return: the service, or a no-op that always gives the fallback variant when the feature is off."""
    return _service
