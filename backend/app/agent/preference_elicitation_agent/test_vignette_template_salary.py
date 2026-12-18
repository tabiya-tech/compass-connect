"""
Tests for the salary unit in the vignette template prompt.
"""
from types import SimpleNamespace

import pytest

from app.agent.preference_elicitation_agent.types import VignetteTemplate
from app.agent.preference_elicitation_agent.vignette_personalizer import VignettePersonalizer
from app.countries import Country


def _given_template() -> VignetteTemplate:
    return VignetteTemplate(
        template_id="financial_01",
        category="financial",
        trade_off={"dimension_a": "salary", "dimension_b": "job_security"},
        option_a={"high_dimensions": ["salary"], "low_dimensions": ["job_security"], "salary_range": [8000, 12000]},
        option_b={"high_dimensions": ["job_security"], "low_dimensions": ["salary"], "salary_range": [5000, 7000]},
    )


def _format_for(country: Country) -> str:
    # _format_template only reads the user's country, so a stand-in object is enough
    given_personalizer = SimpleNamespace(_country_of_user=country)
    return VignettePersonalizer._format_template(given_personalizer, _given_template())  # pylint: disable=protected-access


class TestVignetteTemplateSalaryUnit:
    def test_zambian_user_gets_kwacha_salaries(self):
        # GIVEN a Zambian user
        # WHEN the template is formatted
        actual_text = _format_for(Country.ZAMBIA)

        # THEN the salaries are given in kwacha as they are
        assert "[8000, 12000] ZMW/month\n" in actual_text
        assert "local currency" not in actual_text

    @pytest.mark.parametrize("given_country", [Country.KENYA, Country.UNSPECIFIED])
    def test_other_users_get_kwacha_only_as_a_reference(self, given_country: Country):
        # GIVEN a user outside Zambia
        # WHEN the template is formatted
        actual_text = _format_for(given_country)

        # THEN the model is told to use the user's local currency
        assert actual_text.count("write realistic amounts in the user's local currency") == 2
