from typing import Any

import pytest
from pydantic import ValidationError

from features.compass_lite.config import CompassExperimentConfig
from features.compass_lite.types import CLASSIC_VARIANT, AssignmentUnit


class TestCompassExperimentConfig:
    def test_parses_the_backend_features_config(self):
        # GIVEN the config as it comes from BACKEND_FEATURES
        given_config: dict[str, Any] = {"unit": "session",
                                        "variants": {"grid_s3_b_d3": 0.25, CLASSIC_VARIANT: 0.5, "grid_s3_b_d6": 0.25}}

        # WHEN it is parsed
        actual = CompassExperimentConfig.model_validate(given_config)

        # THEN the unit and the variants are read
        assert actual.unit == AssignmentUnit.SESSION
        assert actual.variants == given_config["variants"]
        # AND classic comes first, so users outside the coverage get it
        assert actual.ordered_variants[0] == (CLASSIC_VARIANT, given_config["variants"][CLASSIC_VARIANT])

    @pytest.mark.parametrize("given_config", [
        pytest.param({"variants": {CLASSIC_VARIANT: 0.5, "lite": 0.4}}, id="shares do not add up to 1"),
        pytest.param({"variants": {"lite_a": 0.5, "lite_b": 0.5}}, id="no classic bucket"),
        pytest.param({"variants": {CLASSIC_VARIANT: 1.0}}, id="a single bucket"),
        pytest.param({"variants": {CLASSIC_VARIANT: 0.5, "has space": 0.5}}, id="invalid bucket name"),
        pytest.param({"variants": {CLASSIC_VARIANT: 0.5, "lite": "0.5"}}, id="share is not a number"),
        pytest.param({"variants": {CLASSIC_VARIANT: 0.5, "lite": 0.5}, "unit": "device"}, id="unknown unit"),
        pytest.param({"variants": {CLASSIC_VARIANT: 0.5, "lite": 0.5}, "weights": [0.5]}, id="unknown field"),
    ])
    def test_rejects_an_invalid_config(self, given_config: dict[str, Any]):
        # GIVEN an invalid config
        # WHEN it is parsed
        # THEN it is rejected, so the backend fails on startup rather than running a wrong split
        with pytest.raises(ValidationError):
            CompassExperimentConfig.model_validate(given_config)
