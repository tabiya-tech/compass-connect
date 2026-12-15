import json
from datetime import datetime
from typing import Any

import pytest

from app.ab_testing.config import parse_ab_tests_config
from app.ab_testing.types import AssignmentUnit


def _ab_test(**overrides: Any) -> dict[str, Any]:
    """A valid A/B test config, with the given fields replaced."""
    return {"default_arm": "CONTROL", "arms": {"CONTROL": 0.5, "ARM_A": 0.5}} | overrides


class TestParseABTestsConfig:
    def test_parses_every_field(self):
        # GIVEN an A/B test as it comes from BACKEND_AB_TESTS
        given_ab_test: dict[str, Any] = {
            "enabled": True,
            "unit": "session",
            "default_arm": "CONTROL",
            "arms": {"ARM_A": 0.25, "CONTROL": 0.5, "ARM_B": 0.25},
            "bucket_version": 2,
            "targeting": {"signed_up_after": "2027-01-15T00:00:00Z"},
        }

        # WHEN it is parsed
        actual = parse_ab_tests_config(json.dumps({"given_ab_test": given_ab_test}))["given_ab_test"]

        # THEN every field is read
        assert actual.enabled == given_ab_test["enabled"]
        assert actual.unit == AssignmentUnit.SESSION
        assert actual.default_arm == given_ab_test["default_arm"]
        assert actual.arms == given_ab_test["arms"]
        assert actual.bucket_version == given_ab_test["bucket_version"]
        assert actual.targeting.signed_up_after == datetime.fromisoformat(
            given_ab_test["targeting"]["signed_up_after"])

    def test_defaults(self):
        # GIVEN an A/B test with only the required fields
        # WHEN it is parsed
        actual = parse_ab_tests_config(json.dumps({"given_ab_test": _ab_test()}))["given_ab_test"]

        # THEN it is enabled, per user, at bucket version 0, with no targeting
        assert actual.enabled
        assert actual.unit == AssignmentUnit.USER
        assert actual.bucket_version == 0
        assert actual.targeting.signed_up_after is None

    @pytest.mark.parametrize("given_raw", [None, "", "  ", "{}"])
    def test_unset_or_empty_gives_no_ab_tests(self, given_raw: str | None):
        # GIVEN BACKEND_AB_TESTS is unset or empty
        # WHEN it is parsed
        # THEN there are no A/B tests
        assert parse_ab_tests_config(given_raw) == {}

    def test_rejects_invalid_json(self):
        # GIVEN a value that is not JSON
        # WHEN it is parsed
        # THEN it is rejected, so the backend does not start
        with pytest.raises(ValueError, match="BACKEND_AB_TESTS is not valid JSON"):
            parse_ab_tests_config("{not json")

    @pytest.mark.parametrize("given_ab_test", [
        pytest.param(_ab_test(arms={"CONTROL": 0.5, "ARM_A": 0.4}), id="shares do not add up to 1"),
        pytest.param(_ab_test(arms={"CONTROL": 1.0}), id="a single arm"),
        pytest.param(_ab_test(default_arm="OTHER"), id="default arm is not one of the arms"),
        pytest.param(_ab_test(arms={"CONTROL": 0.5, "has space": 0.5}), id="invalid arm key"),
        pytest.param(_ab_test(arms={"CONTROL": 0.5, "ARM_A": "0.5"}), id="share is not a number"),
        pytest.param(_ab_test(arms={"CONTROL": 1.5, "ARM_A": -0.5}), id="share out of range"),
        pytest.param(_ab_test(unit="device"), id="unknown unit"),
        pytest.param(_ab_test(weights=[0.5, 0.5]), id="unknown field"),
        pytest.param(_ab_test(enabled="yes"), id="enabled is not a boolean"),
        pytest.param(_ab_test(bucket_version=-1), id="negative bucket version"),
        pytest.param(_ab_test(targeting={"signed_up_after": "2027-01-15T00:00:00"}),
                     id="targeting date without a timezone"),
        pytest.param(_ab_test(targeting={"country": "ZM"}), id="unknown targeting rule"),
    ])
    def test_rejects_an_invalid_ab_test(self, given_ab_test: dict[str, Any]):
        # GIVEN an invalid A/B test config
        # WHEN it is parsed
        # THEN it is rejected, so the backend does not start rather than running a wrong split
        with pytest.raises(ValueError):
            parse_ab_tests_config(json.dumps({"given_ab_test": given_ab_test}))

    @pytest.mark.parametrize("given_key", [
        pytest.param("has space", id="not a letter, digit or underscore"),
        pytest.param("a" * 25, id="longer than a Sentry tag allows"),
    ])
    def test_rejects_an_invalid_ab_test_key(self, given_key: str):
        # GIVEN an A/B test with an invalid key
        # WHEN the config is parsed
        # THEN it is rejected
        with pytest.raises(ValueError):
            parse_ab_tests_config(json.dumps({given_key: _ab_test()}))

    def test_accepts_the_longest_ab_test_key(self):
        # GIVEN an A/B test whose key is as long as a Sentry tag allows
        given_key = "a" * 24

        # WHEN the config is parsed
        # THEN it is accepted
        assert given_key in parse_ab_tests_config(json.dumps({given_key: _ab_test()}))
