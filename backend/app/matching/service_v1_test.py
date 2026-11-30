"""Tests for `MatchingServiceV1` in `app/matching/service_v1.py`."""

from unittest.mock import AsyncMock

import pytest

from app.matching.client import MatchingServiceClient
from app.matching.matching_types import PreferenceVector, Skill, SkillsVector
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
