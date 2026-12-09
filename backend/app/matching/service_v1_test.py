"""Tests for `MatchingServiceV1` in `app/matching/service_v1.py`."""

from unittest.mock import AsyncMock

import pytest

from app.matching.client import MatchingServiceClient
from app.matching.matching_types import MatchingRequest, PreferenceVector, Skill, SkillsVector
from app.matching.service_v1 import MatchingServiceV1, _ResponseList


@pytest.mark.asyncio
async def test_generate_recommendations_calls_the_match_endpoint():
    # GIVEN a matching service client that answers with no recommendations
    given_client = AsyncMock(spec=MatchingServiceClient)
    given_client.process_request.return_value = _ResponseList.model_validate([])
    given_service = MatchingServiceV1(given_client)

    # WHEN recommendations are generated for a user
    actual_result = await given_service.generate_recommendations(
        youth_id="user-1",
        city="Tegucigalpa",
        province="Francisco Morazán",
        skills_vector=SkillsVector(top_skills=[Skill(origin_uuid="uuid", preferred_label="label", proficiency=0.5)]),
        preference_vector=PreferenceVector(
            earnings_per_month=0.5, physical_demand=0.5, social_interaction=0.5, career_growth=0.5
        ),
    )

    # THEN the request goes to `/match`, the production endpoint, not the retired `/match_v4`
    assert given_client.process_request.await_args.args[1] == "/match"
    # AND an empty response gives an empty result for the user
    assert actual_result.user_id == "user-1"
    assert actual_result.opportunities == []


def _given_match_response(user_id: str) -> list[dict]:
    """A `POST /match` response for one user, using the fields the matching service documents."""
    score_breakdown = {
        "u_hat": 0.71,
        "p_hat": 0.64,
        "p_hat_source": "concat_cosine_whitened",
        "essential_coverage": 0.75,
        "skill_match_level": "strong",
        "coverage_gamma": 1.0,
        "coverage_factor": 0.75,
        "location_tier_factor": 1.0,
        "demand_score": 0.4,
        "demand_label": "Medium",
        "skill_components": {"loc": None, "ess": 0.8, "opt": 0.3, "grp": None},
    }
    matched_skills = {
        "essential_skill_matches": [
            {
                "job_skill_id": "job-skill-1",
                "job_skill_label": "customer service",
                "best_user_skill_id": "user-skill-1",
                "best_user_skill_label": "customer service",
                "similarity": 1.0,
                "meets_threshold": True,
                "match_tier": "exact",
            }
        ],
        "optional_exact_matches": [],
        "skill_group_matches": [],
    }
    return [
        {
            "user_id": user_id,
            "opportunity_recommendations": [
                {
                    "uuid": "job-1",
                    "originUuid": "source-job-1",
                    "rank": 1,
                    "opportunity_title": "Customer Service Representative",
                    "related_occupation_id": "occ-1",
                    "posted_date": "2026-11-01",
                    "employer": "Acme Ltd",
                    "location": "Nairobi",
                    "final_score": 0.4544,
                    "is_eligible": True,
                    "justification": "Strong match on your customer service skills.",
                    "score_breakdown": score_breakdown,
                    "matched_skills": matched_skills,
                    "matched_preferences": [],
                    "matched_work_activities": None,
                }
            ],
            "occupation_recommendations": [
                {
                    "uuid": "occ-1",
                    "rank": 1,
                    "occupation_label": "Customer service representative",
                    "is_eligible": True,
                    "justification": "Strong match on your customer service skills.",
                    "salary_range": "Medium",
                    "typical_tasks": ["Answer customer questions"],
                    "career_path_next_steps": [],
                    "final_score": 0.5,
                    "score_breakdown": score_breakdown,
                    "matched_skills": matched_skills,
                }
            ],
            "skill_gap_recommendations": [
                {
                    "skill_id": "gap-1",
                    "skill_label": "use spreadsheets software",
                    "proximity_score": 0.71,
                    "job_unlock_count": 6,
                    "combined_score": 0.684,
                    "reasoning": "Similar to your 'customer service' skill.",
                }
            ],
        }
    ]


@pytest.mark.asyncio
async def test_generate_recommendations_maps_the_match_response():
    # GIVEN a matching service client that answers with a full `/match` response
    given_client = AsyncMock(spec=MatchingServiceClient)
    given_client.process_request.return_value = _ResponseList.model_validate(_given_match_response("user-1"))
    given_service = MatchingServiceV1(given_client)

    # WHEN recommendations are generated for the user
    actual_result = await given_service.generate_recommendations(
        youth_id="user-1",
        city="Nairobi",
        province="Nairobi",
        skills_vector=SkillsVector(top_skills=[Skill(origin_uuid="uuid", preferred_label="label", proficiency=0.5)]),
        preference_vector=PreferenceVector(
            earnings_per_month=0.5, physical_demand=0.5, social_interaction=0.5, career_growth=0.5
        ),
    )

    # THEN the opportunity, occupation and skill gap are all mapped
    assert [o.uuid for o in actual_result.opportunities] == ["job-1"]
    assert actual_result.opportunities[0].matched_skill_labels == ["customer service"]
    assert [o.uuid for o in actual_result.occupations] == ["occ-1"]
    assert [g.skill_id for g in actual_result.skill_gaps] == ["gap-1"]
    # AND the fields that are new on `/match` are kept in the raw payload
    actual_opportunity_raw = actual_result.opportunities[0].raw
    assert actual_opportunity_raw["score_breakdown"]["essential_coverage"] == 0.75
    assert actual_opportunity_raw["score_breakdown"]["skill_match_level"] == "strong"
    assert actual_opportunity_raw["score_breakdown"]["location_tier_factor"] == 1.0
    assert actual_opportunity_raw["matched_skills"]["essential_skill_matches"][0]["match_tier"] == "exact"
    assert actual_opportunity_raw["posted_date"] == "2026-11-01"
    assert actual_result.occupations[0].raw["typical_tasks"] == ["Answer customer questions"]


def test_unset_preferences_are_left_out_of_the_request():
    # GIVEN a preference vector that only sets the required dimensions
    given_preferences = PreferenceVector(
        earnings_per_month=0.7, physical_demand=0.5, social_interaction=0.5, career_growth=0.8
    )

    # WHEN it is serialized for the matching service
    actual_json = MatchingRequest(
        user_id="user-1",
        skills_vector=SkillsVector(top_skills=[]),
        preference_vector=given_preferences,
    ).to_json()

    # THEN the unset dimensions are omitted, so `/match` treats them as neutral (0.5)
    # rather than as a strong aversion (0)
    actual_preferences = actual_json["preference_vector"]
    assert "task_content" not in actual_preferences
    assert "work_flexibility" not in actual_preferences
    assert "social_meaning" not in actual_preferences
