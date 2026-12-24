from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agent.skill_linker.llm_pipeline.config import ExperiencePipelineConfig
from app.agent.skill_linker.llm_pipeline.pipeline import ExperiencePipeline
from app.countries import Country


class TestExperiencePipeline:
    @pytest.mark.asyncio
    async def test_runs_for_an_experience_without_a_work_type(self):
        # GIVEN a pipeline whose tools make no external calls
        with patch("app.agent.skill_linker.llm_pipeline.pipeline.ClusterResponsibilitiesTool") as mock_cluster_tool, \
                patch("app.agent.skill_linker.llm_pipeline.pipeline.InferOccupationTool"), \
                patch("app.agent.skill_linker.llm_pipeline.pipeline.SkillLinkingTool"), \
                patch("app.agent.skill_linker.llm_pipeline.pipeline.PickTopSkillsTool"):
            mock_cluster_tool.return_value.execute = AsyncMock(return_value=MagicMock(clusters=[]))
            given_pipeline = ExperiencePipeline(config=ExperiencePipelineConfig(), search_services=MagicMock())

            # WHEN it runs for an experience with no work type, as for self-employment
            actual_response = await given_pipeline.execute(experience_title="Selling tomatoes",
                                                           responsibilities=["I sell tomatoes"],
                                                           company_name=None,
                                                           country_of_interest=Country.KENYA,
                                                           work_type=None)

        # THEN expect the responsibilities to have reached the first step
        mock_cluster_tool.return_value.execute.assert_awaited_once()
        # AND expect a response instead of an error
        assert actual_response.top_skills == []
