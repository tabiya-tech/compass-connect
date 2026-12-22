"""
Tests for the skill gap to training conversion in the recommendation interface.
"""
import pytest

from app.agent.recommender_advisor_agent.recommendation_interface import convert_skill_gaps_to_trainings
from app.app_config import ApplicationConfig, set_application_config
from app.career_explorer.config import CareerExplorerConfig
from app.countries import Country


def _given_skill_gap(skill_label: str) -> dict:
    return {
        "skill_id": "skill_1",
        "skill_label": skill_label,
        "proximity_score": 0.8,
        "job_unlock_count": 3,
        "combined_score": 0.7,
        "reasoning": "Learning this skill would help unlock 3 jobs.",
    }


@pytest.fixture
def given_config(setup_application_config: ApplicationConfig):
    def _set(default_country_of_user: Country, career_explorer_country: str = "your country") -> None:
        set_application_config(setup_application_config.model_copy(update={
            "default_country_of_user": default_country_of_user,
            "career_explorer_config": CareerExplorerConfig(country=career_explorer_country),
        }))

    return _set


class TestConvertSkillGapsToTrainings:
    def test_zambian_deployment_gets_the_curated_zambian_course(self, given_config):
        # GIVEN a deployment for Zambia
        given_config(Country.ZAMBIA)
        # AND a skill gap that has a curated Zambian course
        given_gaps = [_given_skill_gap("python")]

        # WHEN the skill gaps are converted to trainings
        actual_trainings = convert_skill_gaps_to_trainings(given_gaps)

        # THEN the curated course is recommended
        assert len(actual_trainings) == 1
        assert actual_trainings[0].training_title == "Python for Data Science and Development"
        assert "UNZA" in actual_trainings[0].provider

    def test_deployment_with_zambia_as_career_explorer_country_gets_the_curated_zambian_course(self, given_config):
        # GIVEN a deployment whose Career Explorer country is Zambia, without a default country of user
        given_config(Country.UNSPECIFIED, career_explorer_country="Zambia")
        given_gaps = [_given_skill_gap("python")]

        # WHEN the skill gaps are converted to trainings
        actual_trainings = convert_skill_gaps_to_trainings(given_gaps)

        # THEN the curated course is recommended
        assert actual_trainings[0].training_title == "Python for Data Science and Development"

    @pytest.mark.parametrize("given_country", [Country.KENYA, Country.UNSPECIFIED])
    def test_other_deployments_get_a_generic_training_without_zambian_providers(self, given_config, given_country):
        # GIVEN a deployment that is not for Zambia
        given_config(given_country)
        # AND a skill gap that has a curated Zambian course
        given_gaps = [_given_skill_gap("python")]

        # WHEN the skill gaps are converted to trainings
        actual_trainings = convert_skill_gaps_to_trainings(given_gaps)

        # THEN a generic training is recommended
        assert len(actual_trainings) == 1
        assert actual_trainings[0].provider == "Various training providers"
        # AND nothing in it refers to Zambia
        actual_text = actual_trainings[0].model_dump_json()
        assert "ZMW" not in actual_text
        assert "Lusaka" not in actual_text
        assert "UNZA" not in actual_text
