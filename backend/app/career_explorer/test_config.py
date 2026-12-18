"""
Tests for the Career Explorer configuration.
"""
from app.career_explorer.config import parse_career_explorer_config


class TestParseCareerExplorerConfig:
    def test_default_country_is_neutral(self):
        # GIVEN no Career Explorer configuration
        given_raw_config = None

        # WHEN it is parsed
        actual_config = parse_career_explorer_config(given_raw_config)

        # THEN the country does not name any partner's country
        assert actual_config.country == "your country"

    def test_configured_country_is_used(self):
        # GIVEN a Career Explorer configuration with a country
        given_raw_config = '{"country": "Mexico"}'

        # WHEN it is parsed
        actual_config = parse_career_explorer_config(given_raw_config)

        # THEN the configured country is used
        assert actual_config.country == "Mexico"
