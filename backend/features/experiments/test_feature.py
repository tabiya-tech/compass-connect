from collections.abc import Awaitable, Iterator
from typing import Any

import pytest
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import ValidationError

from common_libs.test_utilities.mock_auth import MockAuth
from features.experiments.feature import ExperimentsFeature
from features.experiments.growthbook_service import GrowthBookExperimentService
from features.experiments.service import NoOpExperimentService, get_experiment_service, set_experiment_service


@pytest.fixture(autouse=True)
def reset_service() -> Iterator[None]:
    yield
    set_experiment_service(NoOpExperimentService())


class TestExperimentsFeature:
    @pytest.mark.asyncio
    async def test_valid_config_sets_the_growthbook_service(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN a valid config
        given_config: dict[str, Any] = {"experiments": {"given_experiment": {
            "default_variant": "CONTROL", "variants": {"CONTROL": 0.5, "VARIANT_A": 0.5}}}}
        feature = ExperimentsFeature()

        # WHEN the feature is initialized
        await feature.init(given_config, await in_memory_application_database)

        # THEN experiments are assigned with GrowthBook
        assert isinstance(get_experiment_service(), GrowthBookExperimentService)
        # AND the assignments API is served
        router = feature.get_api_router(MockAuth())
        assert [route.path for route in router.routes] == ["/assignments"]  # type: ignore[attr-defined]

        # AND WHEN it is torn down
        await feature.tear_down()

        # THEN the no-op service is back
        assert isinstance(get_experiment_service(), NoOpExperimentService)

    @pytest.mark.asyncio
    async def test_invalid_config_keeps_the_no_op_service(
            self, in_memory_application_database: Awaitable[AsyncIOMotorDatabase]):
        # GIVEN an invalid config
        given_config: dict[str, Any] = {"experiments": {"given_experiment": {
            "default_variant": "CONTROL", "variants": {"CONTROL": 0.5, "VARIANT_A": 0.4}}}}
        feature = ExperimentsFeature()

        # WHEN the feature is initialized
        # THEN it raises, so the loader marks it as failed_to_init
        with pytest.raises(ValidationError):
            await feature.init(given_config, await in_memory_application_database)
        # AND everyone keeps getting the fallback variant
        assert isinstance(get_experiment_service(), NoOpExperimentService)
