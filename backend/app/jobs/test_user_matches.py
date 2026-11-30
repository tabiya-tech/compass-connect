"""Tests for the mapping of the matching service's opportunities in `app/jobs/user_matches.py`."""

from app.jobs.user_matches import _enrich_matched_jobs  # pylint: disable=protected-access
from app.matching.matching_types import CompassOpportunity


def _opportunity(matched_skills: dict) -> CompassOpportunity:
    return CompassOpportunity(uuid="job-1", rank=1, opportunity_title="Cocinero", raw={"matched_skills": matched_skills})


class TestMatchedSkills:
    def test_lists_the_user_skills_behind_the_essential_skills_that_were_met(self):
        # GIVEN a job that met two essential skills (with the same user skill), missed one, and has an optional
        # skill the matching service names with the job's label
        given_opportunity = _opportunity({
            "essential_skill_matches": [
                {"job_skill_label": "pesar frutas", "best_user_skill_label": "verificar frutas", "meets_threshold": True},
                {"job_skill_label": "cortar verduras", "best_user_skill_label": "verificar frutas",
                 "meets_threshold": True},
                {"job_skill_label": "atención al cliente", "best_user_skill_label": "responder consultas",
                 "meets_threshold": False},
            ],
            "optional_exact_matches": [{"skill_id": "s1", "skill_label": "etiqueta del puesto"}],
        })

        # WHEN the opportunity is mapped
        actual = _enrich_matched_jobs([given_opportunity])

        # THEN only the user's skills that matched are listed, once each
        assert actual[0].matched_skills == ["verificar frutas"]

    def test_no_matched_skills_in_the_payload(self):
        # GIVEN an opportunity without the matched skills (e.g. from another matching service version)
        given_opportunity = CompassOpportunity(uuid="job-1", rank=1, opportunity_title="Cocinero")

        # WHEN it is mapped
        actual = _enrich_matched_jobs([given_opportunity])

        # THEN the list is empty
        assert actual[0].matched_skills == []
