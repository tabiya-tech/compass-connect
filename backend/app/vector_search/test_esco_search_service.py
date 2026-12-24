from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

from app.vector_search.esco_entities import OccupationEntity
from app.vector_search.esco_search_service import OccupationSkillSearchService, clear_caches
from app.vector_search.similarity_search_service import FilterSpec

_MODEL_ID = str(ObjectId())


def _occupation() -> OccupationEntity:
    occupation_id = str(ObjectId())
    return OccupationEntity(id=occupation_id, modelId=_MODEL_ID, UUID=occupation_id, preferredLabel="baker",
                            altLabels=[], description="", code="1234", score=0.9)


def _relation(skill_label: str) -> dict:
    return {"modelId": ObjectId(_MODEL_ID), "relationType": "essential", "signallingValueLabel": "",
            "skills": {"skillId": ObjectId(), "UUID": skill_label, "preferredLabel": skill_label,
                       "skillType": "knowledge"}}


def _given_service(*, found: list[OccupationEntity], relations: list[dict]) -> OccupationSkillSearchService:
    service = OccupationSkillSearchService(MagicMock(), MagicMock(), _MODEL_ID)
    service.occupation_search_service.search = AsyncMock(return_value=found)
    service.relations_collection = MagicMock()
    service.relations_collection.aggregate.return_value.to_list = AsyncMock(return_value=relations)
    return service


class TestOccupationSkillSearchService:
    @pytest.fixture(autouse=True)
    async def _clear_caches(self):
        await clear_caches()
        yield
        await clear_caches()

    @pytest.mark.asyncio
    async def test_search_occupations_does_not_load_skills(self):
        # GIVEN an occupation that matches the query and has a skill
        given_occupation = _occupation()
        given_service = _given_service(found=[given_occupation], relations=[_relation("bake bread")])
        given_filter = FilterSpec(UUID=[given_occupation.UUID])

        # WHEN only the occupations are searched
        actual_occupations = await given_service.search_occupations(query="baker", filter_spec=given_filter, k=3)

        # THEN the matching occupation is returned
        assert actual_occupations == [given_occupation]
        given_service.occupation_search_service.search.assert_awaited_once_with(
            query="baker", filter_spec=given_filter, k=3)
        # AND no skills are loaded
        given_service.relations_collection.aggregate.assert_not_called()

    @pytest.mark.asyncio
    async def test_search_returns_occupations_with_their_skills(self):
        # GIVEN an occupation that matches the query and has a skill
        given_occupation = _occupation()
        given_service = _given_service(found=[given_occupation], relations=[_relation("bake bread")])

        # WHEN the occupations are searched together with their skills
        actual_occupations_skills = await given_service.search(query="baker")

        # THEN the matching occupation is returned with its skill
        assert [entity.occupation for entity in actual_occupations_skills] == [given_occupation]
        assert [skill.preferredLabel for skill in actual_occupations_skills[0].associated_skills] == ["bake bread"]
