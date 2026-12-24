import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.llm_pipeline.tools.infer_occupation import InferOccupationTool, InferOccupationToolOutput
from app.agent.skill_linker.llm_pipeline.tools.relevance_ranker import EntityRelevanceRankerOutput
from app.countries import Country
from app.vector_search.esco_entities import AssociatedSkillEntity, OccupationEntity, OccupationSkillEntity
from app.vector_search.esco_search_service import OccupationSearchService, OccupationSkillSearchService

_TOOL_MODULE = "app.agent.skill_linker.llm_pipeline.tools.infer_occupation.tool"


def _occupation(uuid: str, *, code: str = "1234") -> OccupationEntity:
    return OccupationEntity(id=uuid, UUID=uuid, preferredLabel=uuid, altLabels=[], description="", code=code, score=0.0)


def _with_skills(occupation: OccupationEntity) -> OccupationSkillEntity:
    skill_uuid = f"skill of {occupation.UUID}"
    return OccupationSkillEntity(occupation=occupation, associated_skills=[
        AssociatedSkillEntity(id=skill_uuid, UUID=skill_uuid, preferredLabel=skill_uuid, altLabels=[], description="",
                              skillType="knowledge", relationType="essential", score=0.0)])


def _given_occupation_skill_search_service(*, found: list[OccupationEntity],
                                           found_unseen: list[OccupationEntity] | None = None) -> MagicMock:
    """A service that finds the same occupations for every title, and others when the search is filtered."""

    async def _search_occupations(*, query: str, k: int, filter_spec=None):  # pylint: disable=unused-argument
        return (found_unseen or []) if filter_spec else found

    async def _get_skills_of_occupations(*, occupations: list[OccupationEntity]):
        return [_with_skills(occupation) for occupation in occupations]

    service = MagicMock(spec=OccupationSkillSearchService)
    service.search_occupations = AsyncMock(side_effect=_search_occupations)
    service.get_skills_of_occupations = AsyncMock(side_effect=_get_skills_of_occupations)
    return service


def _occupations_with_loaded_skills(service: MagicMock) -> list[str]:
    return [occupation.UUID for call in service.get_skills_of_occupations.call_args_list
            for occupation in call.kwargs["occupations"]]


async def _execute(*, service: MagicMock, most_relevant: list[OccupationEntity],
                   work_type: WorkType = WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
                   unseen_occupations: list[OccupationEntity] | None = None
                   ) -> tuple[InferOccupationToolOutput, AsyncMock]:
    """Run the tool with one contextual title and a ranker that picks the given occupations."""
    occupation_search_service = MagicMock(spec=OccupationSearchService)
    occupation_search_service.get_by_esco_code = AsyncMock(return_value=unseen_occupations or [])
    with patch(f"{_TOOL_MODULE}._ContextualizationLLM") as mock_llm_class, \
            patch(f"{_TOOL_MODULE}._OccupationRanker") as mock_ranker_class:
        mock_llm_class.return_value.execute = AsyncMock(
            return_value=MagicMock(contextual_titles=["Contextual Title"], llm_stats=[]))
        mock_rank = AsyncMock(
            return_value=EntityRelevanceRankerOutput(most_relevant=most_relevant, remaining=[], llm_stats=[]))
        mock_ranker_class.return_value.execute = mock_rank
        tool = InferOccupationTool(occupation_skill_search_service=service,
                                   occupation_search_service=occupation_search_service)
        output = await tool.execute(experience_title="Baker", work_type=work_type, responsibilities=["I bake bread"],
                                    country_of_interest=Country.UNSPECIFIED, number_of_titles=1, top_k=2, top_p=30)
    return output, mock_rank


class TestInferOccupationTool:
    @pytest.mark.asyncio
    async def test_loads_skills_of_the_most_relevant_occupations_only(self):
        # GIVEN three occupations that match the titles
        given_a, given_b, given_c = _occupation("a"), _occupation("b"), _occupation("c")
        given_service = _given_occupation_skill_search_service(found=[given_a, given_b, given_c])

        # WHEN the occupations are inferred, and c and a are ranked as the most relevant
        actual_output, actual_rank = await _execute(service=given_service, most_relevant=[given_c, given_a])

        # THEN every candidate is ranked once, although each title found it
        assert actual_rank.call_args.kwargs["occupations"] == [given_a, given_b, given_c]
        # AND the skills are loaded for the most relevant occupations only
        assert _occupations_with_loaded_skills(given_service) == ["a", "c"]
        # AND the most relevant occupations are returned with their skills
        assert actual_output.esco_occupations == [_with_skills(given_a), _with_skills(given_c)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_work_type", [WorkType.UNSEEN_UNPAID, None])
    async def test_loads_no_skills_of_irrelevant_unseen_occupations(self, given_work_type: WorkType | None):
        # GIVEN a seen occupation and two unseen occupations that match the titles
        given_seen = _occupation("seen")
        given_unseen = [_occupation("unseen 1", code="I41_0_1"), _occupation("unseen 2", code="I41_0_2")]
        given_service = _given_occupation_skill_search_service(found=[given_seen], found_unseen=given_unseen)

        # WHEN the occupations of an experience that may be unseen work are inferred
        # AND the first unseen occupation is ranked as the most relevant
        actual_output, actual_rank = await _execute(service=given_service, most_relevant=[given_unseen[0]],
                                                    work_type=given_work_type, unseen_occupations=given_unseen)

        # THEN the seen and the unseen occupations are ranked
        assert actual_rank.call_args.kwargs["occupations"] == [given_seen, *given_unseen]
        # AND the skills are loaded for the most relevant occupation only
        assert _occupations_with_loaded_skills(given_service) == ["unseen 1"]
        assert actual_output.esco_occupations == [_with_skills(given_unseen[0])]

    @pytest.mark.asyncio
    async def test_keeps_the_other_occupations_when_loading_skills_fails(self, caplog: pytest.LogCaptureFixture):
        # GIVEN two occupations that match the titles
        given_a, given_b = _occupation("a"), _occupation("b")
        given_service = _given_occupation_skill_search_service(found=[given_a, given_b])
        # AND the skills of the first one fail to load
        given_service.get_skills_of_occupations.side_effect = [RuntimeError("db error"), [_with_skills(given_b)]]

        # WHEN the occupations are inferred, and both are relevant
        actual_output, _ = await _execute(service=given_service, most_relevant=[given_a, given_b])

        # THEN the other occupation is returned with its skills
        assert actual_output.esco_occupations == [_with_skills(given_b)]
        # AND the failure is logged with the name of the occupation
        assert "Failed to load the skills of occupation 'a'. Error: db error" in caplog.text

    @pytest.mark.asyncio
    async def test_keeps_the_occupations_of_the_other_titles_when_a_search_fails(
            self, caplog: pytest.LogCaptureFixture):
        # GIVEN an occupation that matches the titles
        given_a = _occupation("a")
        given_service = _given_occupation_skill_search_service(found=[given_a])

        # AND the search fails for one of the two titles
        async def _fail_for_baker(*, query: str, k: int):  # pylint: disable=unused-argument
            if query == "baker":
                raise RuntimeError("db error")
            return [given_a]

        given_service.search_occupations.side_effect = _fail_for_baker

        # WHEN the occupations are inferred
        actual_output, _ = await _execute(service=given_service, most_relevant=[given_a])

        # THEN the occupation found by the other title is returned
        assert actual_output.esco_occupations == [_with_skills(given_a)]
        # AND the failure is logged with the title
        assert "Failed to search the occupations for title 'baker'. Error: db error" in caplog.text

    @pytest.mark.asyncio
    async def test_does_not_swallow_cancellation_when_loading_skills(self):
        # GIVEN an occupation that matches the titles
        given_a = _occupation("a")
        given_service = _given_occupation_skill_search_service(found=[given_a])
        # AND loading its skills is cancelled
        given_service.get_skills_of_occupations.side_effect = asyncio.CancelledError()

        # WHEN the occupations are inferred
        # THEN expect the cancellation to propagate rather than be logged and skipped
        with pytest.raises(asyncio.CancelledError):
            await _execute(service=given_service, most_relevant=[given_a])
