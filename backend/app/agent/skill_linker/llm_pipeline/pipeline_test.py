from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agent.agent_types import LLMStats
from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.linker import SkillLinkerUnavailableError
from app.agent.skill_linker.llm_pipeline.config import ExperiencePipelineConfig
from app.agent.skill_linker.llm_pipeline.pipeline import ExperiencePipeline
from app.agent.skill_linker.llm_pipeline.tools.cluster_responsibilities.types import Cluster, \
    ClusterResponsibilitiesResponse
from app.agent.skill_linker.llm_pipeline.tools.pick_top_skills.types import PickTopSkillsToolOutput
from app.agent.skill_linker.llm_pipeline.types import ClusterPipelineResult
from app.countries import Country
from app.vector_search.esco_entities import SkillEntity


def _given_pipeline_with_clusters(*, cluster_results: list[ClusterPipelineResult | Exception],
                                  llm_stats: list[LLMStats]) -> ExperiencePipeline:
    """A pipeline that groups the responsibilities into one cluster per result, and picks every skill it finds."""
    with patch("app.agent.skill_linker.llm_pipeline.pipeline.ClusterResponsibilitiesTool") as mock_cluster_tool, \
            patch("app.agent.skill_linker.llm_pipeline.pipeline.PickTopSkillsTool") as mock_picker:
        mock_cluster_tool.return_value.execute = AsyncMock(return_value=ClusterResponsibilitiesResponse(
            clusters=[Cluster(cluster_name=f"cluster {i}", responsibilities=["I bake bread"])
                      for i in range(len(cluster_results))],
            llm_stats=llm_stats))
        mock_picker.return_value.execute = AsyncMock(
            side_effect=lambda *, skills_to_rank, **_: PickTopSkillsToolOutput(
                picked_skills=skills_to_rank, remaining_skills=[], llm_stats=[]))
        pipeline = ExperiencePipeline(config=ExperiencePipelineConfig(), search_services=MagicMock())
    pipeline.handle_cluster = AsyncMock(side_effect=cluster_results)
    return pipeline


async def _execute(pipeline: ExperiencePipeline):
    return await pipeline.execute(experience_title="Baker", responsibilities=["I bake bread"], company_name=None,
                                  country_of_interest=Country.KENYA, work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT)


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

    @pytest.mark.asyncio
    async def test_raises_when_every_cluster_fails(self):
        # GIVEN a pipeline whose clusters all fail
        given_error = RuntimeError("the embeddings service is down")
        given_llm_stats = [LLMStats(prompt_token_count=1, response_token_count=1, response_time_in_sec=0.1)]
        given_pipeline = _given_pipeline_with_clusters(cluster_results=[given_error, RuntimeError("db down")],
                                                       llm_stats=given_llm_stats)

        # WHEN the pipeline is executed
        # THEN an error is raised, so that the caller can tell it from an experience without skills
        with pytest.raises(SkillLinkerUnavailableError) as actual_error:
            await _execute(given_pipeline)
        assert actual_error.value.__cause__ is given_error
        # AND the error has the stats of the LLM calls made before the failure
        assert actual_error.value.llm_stats == given_llm_stats

    @pytest.mark.asyncio
    async def test_keeps_the_skills_of_the_other_clusters_when_one_fails(self):
        # GIVEN a pipeline with a cluster that fails and one that finds a skill
        given_skill = SkillEntity(id="bake", UUID="bake", preferredLabel="bake bread", altLabels=[], description="",
                                  skillType="knowledge", score=0.9)
        given_result = ClusterPipelineResult(responsibilities_cluster_name="cluster 1",
                                             responsibilities=["I bake bread"], contextual_titles=["Baker"],
                                             esco_occupations=[], skills=[given_skill], llm_stats=[])
        given_pipeline = _given_pipeline_with_clusters(cluster_results=[RuntimeError("db down"), given_result],
                                                       llm_stats=[])

        # WHEN the pipeline is executed
        actual_response = await _execute(given_pipeline)

        # THEN the skill of the other cluster is returned
        assert actual_response.top_skills == [given_skill]

    @pytest.mark.asyncio
    async def test_returns_no_skills_when_the_clusters_succeed_without_any(self):
        # GIVEN a pipeline with a cluster that works, but finds no skills
        given_result = ClusterPipelineResult(responsibilities_cluster_name="cluster 0",
                                             responsibilities=["I bake bread"], contextual_titles=[],
                                             esco_occupations=[], skills=[], llm_stats=[])
        given_pipeline = _given_pipeline_with_clusters(cluster_results=[given_result], llm_stats=[])

        # WHEN the pipeline is executed
        actual_response = await _execute(given_pipeline)

        # THEN no error is raised, because the experience was linked to no skills
        assert actual_response.top_skills == []
