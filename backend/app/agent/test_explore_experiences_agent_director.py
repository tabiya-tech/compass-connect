# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for linking an experience to skills in the ``ExploreExperiencesAgentDirector``."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agent.agent_types import LLMStats
from app.agent.experience.experience_entity import ExperienceEntity, ResponsibilitiesData
from app.agent.explore_experiences_agent_director import ExploreExperiencesAgentDirector
from app.agent.skill_linker.linker import ISkillLinker, SkillLinkerUnavailableError
from app.agent.skill_linker.llm_pipeline import ExperiencePipelineConfig
from app.countries import Country

_DIRECTOR_MODULE = "app.agent.explore_experiences_agent_director"


class TestLinkAndRank:
    """Tests for ``_link_and_rank``."""

    @pytest.mark.asyncio
    async def test_the_conversation_goes_on_without_skills_when_the_linker_is_unavailable(
            self, caplog: pytest.LogCaptureFixture):
        # GIVEN a skill linker that is unavailable, after it made an LLM call
        given_llm_stats = [LLMStats(prompt_token_count=1, response_token_count=1, response_time_in_sec=0.1)]
        given_linker = MagicMock(spec=ISkillLinker)
        given_linker.execute = AsyncMock(
            side_effect=SkillLinkerUnavailableError("the classifier is down", llm_stats=given_llm_stats))
        given_director = ExploreExperiencesAgentDirector(conversation_manager=MagicMock(),
                                                         search_services=MagicMock(),
                                                         experience_pipeline_config=ExperiencePipelineConfig(),
                                                         skill_linker=given_linker)
        # AND an experience to link
        given_experience = ExperienceEntity(experience_title="Baker",
                                            responsibilities=ResponsibilitiesData(responsibilities=["I bake bread"]))

        # WHEN the experience is linked
        with patch(f"{_DIRECTOR_MODULE}.ExperienceSummarizer") as mock_summarizer, \
                patch(f"{_DIRECTOR_MODULE}.t", side_effect=lambda _namespace, key, **kwargs: f"{key} {kwargs}"):
            mock_summarizer.return_value.execute = AsyncMock(return_value="A summary")
            actual_output = await given_director._link_and_rank(  # pylint: disable=protected-access
                country_of_user=Country.KENYA, current_experience=given_experience)

        # THEN expect the user to be told that no skills were identified, instead of an error
        assert "exploreExperiences.noSkillsIdentified" in actual_output.message_for_user
        assert not given_experience.top_skills
        # AND expect the stats of the LLM call to be kept
        assert actual_output.llm_stats == given_llm_stats
        # AND expect the outage to be logged
        assert "Failed to link skills for experience title: 'Baker'" in caplog.text
