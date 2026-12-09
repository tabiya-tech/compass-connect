from datetime import datetime
from typing import Any

import pytest
from pydantic import ValidationError

from features.experiments.config import ExperimentsConfig
from features.experiments.types import AssignmentUnit


def _experiment(**overrides: Any) -> dict[str, Any]:
    """A valid experiment config, with the given fields replaced."""
    return {"default_variant": "CONTROL", "variants": {"CONTROL": 0.5, "VARIANT_A": 0.5}} | overrides


class TestExperimentsConfig:
    def test_parses_the_backend_features_config(self):
        # GIVEN the config as it comes from BACKEND_FEATURES
        given_experiment: dict[str, Any] = {
            "enabled": True,
            "unit": "session",
            "default_variant": "CONTROL",
            "variants": {"VARIANT_A": 0.25, "CONTROL": 0.5, "VARIANT_B": 0.25},
            "bucket_version": 2,
            "targeting": {"signed_up_after": "2027-01-15T00:00:00Z"},
        }
        given_config = {"experiments": {"given_experiment": given_experiment}}

        # WHEN it is parsed
        actual = ExperimentsConfig.model_validate(given_config).experiments["given_experiment"]

        # THEN every field is read
        assert actual.enabled == given_experiment["enabled"]
        assert actual.unit == AssignmentUnit.SESSION
        assert actual.default_variant == given_experiment["default_variant"]
        assert actual.variants == given_experiment["variants"]
        assert actual.bucket_version == given_experiment["bucket_version"]
        assert actual.targeting.signed_up_after == datetime.fromisoformat(
            given_experiment["targeting"]["signed_up_after"])

    def test_defaults(self):
        # GIVEN an experiment with only the required fields
        given_config = {"experiments": {"given_experiment": _experiment()}}

        # WHEN it is parsed
        actual = ExperimentsConfig.model_validate(given_config).experiments["given_experiment"]

        # THEN it is enabled, per user, at bucket version 0, with no targeting
        assert actual.enabled
        assert actual.unit == AssignmentUnit.USER
        assert actual.bucket_version == 0
        assert actual.targeting.signed_up_after is None

    def test_no_experiments(self):
        # GIVEN the feature is enabled with no experiments
        # WHEN the config is parsed
        actual = ExperimentsConfig.model_validate({})

        # THEN there are no experiments
        assert actual.experiments == {}

    @pytest.mark.parametrize("given_experiment", [
        pytest.param(_experiment(variants={"CONTROL": 0.5, "VARIANT_A": 0.4}), id="shares do not add up to 1"),
        pytest.param(_experiment(variants={"CONTROL": 1.0}), id="a single variant"),
        pytest.param(_experiment(default_variant="OTHER"), id="default variant is not one of the variants"),
        pytest.param(_experiment(variants={"CONTROL": 0.5, "has space": 0.5}), id="invalid variant key"),
        pytest.param(_experiment(variants={"CONTROL": 0.5, "VARIANT_A": "0.5"}), id="share is not a number"),
        pytest.param(_experiment(variants={"CONTROL": 1.5, "VARIANT_A": -0.5}), id="share out of range"),
        pytest.param(_experiment(unit="device"), id="unknown unit"),
        pytest.param(_experiment(weights=[0.5, 0.5]), id="unknown field"),
        pytest.param(_experiment(enabled="yes"), id="enabled is not a boolean"),
        pytest.param(_experiment(bucket_version=-1), id="negative bucket version"),
        pytest.param(_experiment(targeting={"signed_up_after": "2027-01-15T00:00:00"}),
                     id="targeting date without a timezone"),
        pytest.param(_experiment(targeting={"country": "ZM"}), id="unknown targeting rule"),
    ])
    def test_rejects_an_invalid_experiment(self, given_experiment: dict[str, Any]):
        # GIVEN an invalid experiment config
        # WHEN it is parsed
        # THEN it is rejected, so the feature fails to start rather than running a wrong split
        with pytest.raises(ValidationError):
            ExperimentsConfig.model_validate({"experiments": {"given_experiment": given_experiment}})

    def test_rejects_an_invalid_experiment_key(self):
        # GIVEN an experiment with an invalid key
        # WHEN the config is parsed
        # THEN it is rejected
        with pytest.raises(ValidationError):
            ExperimentsConfig.model_validate({"experiments": {"has space": _experiment()}})
