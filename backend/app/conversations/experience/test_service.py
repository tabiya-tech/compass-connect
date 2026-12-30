from collections.abc import Callable
from unittest.mock import AsyncMock

import pytest

from app.agent.experience import ExperienceEntity, WorkType, Timeline
from app.agent.explore_experiences_agent_director import DiveInPhase, ExperienceState, \
    ExploreExperiencesAgentDirectorState
from app.application_state import ApplicationState, ApplicationStateManager
from app.conversations.experience._types import UpdateExperienceRequest, SkillUpdate, TimelineUpdate
from app.conversation_flows._test_agent_doubles import FakeSkillLinker, a_skill
from app.conversation_flows.projection import project_to_explore_state
from app.conversation_flows.stages._test_fixtures import WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.state import MAX_LINKING_ATTEMPTS, ConversationFlowExperience
from app.conversation_flows.state_updates import diff_flow_state
from app.conversations.experience.service import ExperienceService, ExperienceNotFoundError
from app.countries import Country
from app.metrics.application_state_metrics_recorder.recorder import ApplicationStateMetricsRecorder, \
    IApplicationStateMetricsRecorder
from app.metrics.types import ExperienceChangedEvent, ExperienceExploredEvent, SkillChangedEvent
from app.store.in_memory_application_state_store import InMemoryApplicationStateStore
from app.vector_search.esco_entities import SkillEntity
from common_libs.test_utilities import get_random_user_id, get_random_session_id, get_random_printable_string


class EditableExperienceEntity(ExperienceEntity[tuple[int, SkillEntity]]):
    pass


@pytest.fixture
def mock_metrics_recorder():
    class MockedRecorder(IApplicationStateMetricsRecorder):
        async def get_state(self, session_id: int):
            raise NotImplementedError()

        async def save_state(self, state: ApplicationState, user_id: str):
            raise NotImplementedError()

        async def delete_state(self, session_id: int):
            raise NotImplementedError()

    return MockedRecorder()

@pytest.fixture(autouse=True)
def _mock_application_config(monkeypatch):
    from types import SimpleNamespace
    cfg = SimpleNamespace(
        environment_name="test",
        version_info=SimpleNamespace(to_version_string=lambda: "test-version"),
    )
    # patch both the source and the symbol used inside metrics.types
    monkeypatch.setattr("app.app_config.get_application_config", lambda: cfg)
    monkeypatch.setattr("app.metrics.types.get_application_config", lambda: cfg)
    return cfg

@pytest.fixture
def mock_metrics_service():
    service = AsyncMock()
    service.record_event = AsyncMock()
    return service

def _make_skill_entity(uuid: str, label: str) -> SkillEntity:
    return SkillEntity(
        id=uuid,
        modelId="model",
        UUID=uuid,
        preferredLabel=label,
        altLabels=[label + "_alt"],
        description="desc",
        scopeNote="scope note",
        originUUID="origin_uuid",
        UUIDHistory=[uuid, "origin_uuid"],
        score=1.0,
        skillType="skill/competence"
    )


def _make_editable_experience_entity(uuid: str, title: str, skills=None) -> EditableExperienceEntity:
    return EditableExperienceEntity(
        uuid=uuid,
        experience_title=title,
        company="fooCorp",
        location="fooVille",
        timeline=Timeline(start="2020", end="2021"),
        work_type=WorkType.FORMAL_SECTOR_UNPAID_TRAINEE_WORK,
        esco_occupations=[],
        questions_and_answers=[],
        summary="fooSummary",
        top_skills=skills or []
    )



def _make_experience_entity(uuid: str, title: str, skills=None) -> ExperienceEntity:
    return ExperienceEntity(
        uuid=uuid,
        experience_title=title,
        company="fooCorp",
        location="fooVille",
        timeline=Timeline(start="2020", end="2021"),
        work_type=WorkType.FORMAL_SECTOR_UNPAID_TRAINEE_WORK,
        esco_occupations=[],
        questions_and_answers=[],
        summary="fooSummary",
        top_skills=skills or []
    )


def _make_state_with_experience(session_id: int, exp_uuid: str, exp_title: str, skills=None, dive_in_phase=DiveInPhase.PROCESSED):
    exp_entity = _make_editable_experience_entity(exp_uuid, exp_title, skills)
    exp_state = ExperienceState(dive_in_phase=dive_in_phase, experience=exp_entity)
    director_state = ExploreExperiencesAgentDirectorState(
        session_id=session_id,
        experiences_state={exp_uuid: exp_state},
        explored_experiences=[exp_entity],
        deleted_experiences=[],
        current_experience_uuid=None,
        country_of_user=Country.UNSPECIFIED,
    )
    app_state = ApplicationState.new_state(session_id)
    app_state.explore_experiences_director_state = director_state
    return app_state


class TestGetExperiencesBySessionId:
    @pytest.mark.asyncio
    async def test_success(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        skill = _make_skill_entity("skill1", "Skill One")
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience", [(0, skill)])
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_experiences_by_session_id is called
        result = await service.get_experiences_by_session_id(session_id)

        # THEN it returns the expected experience
        assert len(result) == 1
        exp, dive_in_phase = result[0]
        assert exp.uuid == exp_uuid
        assert exp.experience_title == "Test Experience"
        assert exp.top_skills[0][1].UUID == "skill1"

        assert dive_in_phase == DiveInPhase.PROCESSED

    @pytest.mark.asyncio
    async def test_empty(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with no experiences
        session_id = get_random_session_id()
        director_state = ExploreExperiencesAgentDirectorState(
            session_id=session_id,
            experiences_state={},
            explored_experiences=[],
            current_experience_uuid=None
        )
        app_state = ApplicationState.new_state(session_id)
        app_state.explore_experiences_director_state = director_state
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_experiences_by_session_id is called
        result = await service.get_experiences_by_session_id(session_id)

        # THEN it returns an empty list
        assert result == []

    @pytest.mark.asyncio
    async def test_recorder_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error
        session_id = get_random_session_id()
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_experiences_by_session_id is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.get_experiences_by_session_id(session_id)
        assert error_info.value == given_error


class TestUpdateExperience:
    @pytest.mark.asyncio
    async def test_success(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        skill = _make_skill_entity("skill1", "Skill One")
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience", [(0, skill)])
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        mock_metrics_service.record_event = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        update_payload = UpdateExperienceRequest(
            experience_title="Updated Title",
            top_skills=[SkillUpdate(UUID="skill1", preferredLabel="Skill One Updated")]
        )

        # WHEN update_experience is called
        exp, dive_in_phase = await service.update_experience(user_id, session_id, exp_uuid, update_payload)

        # THEN the experience is updated and returned
        assert exp.uuid == exp_uuid
        assert exp.experience_title == "Updated Title"
        assert dive_in_phase == DiveInPhase.PROCESSED
        mock_metrics_recorder.save_state.assert_called_once()

        # AND the metrics service recorded events
        assert mock_metrics_service.record_event.await_count >= 1
        recorded_events = [call.args[0] for call in mock_metrics_service.record_event.call_args_list]

        # AND verify ExperienceChangedEvent was sent for the experience edit
        exp_changed = next((e for e in recorded_events if isinstance(e, ExperienceChangedEvent)), None)
        assert exp_changed.action == "EDITED"
        assert "experience_title" in (exp_changed.edited_fields or [])

        # AND verify SkillChangedEvent was sent for the skill edit
        skill_changed = next((e for e in recorded_events if isinstance(e, SkillChangedEvent)), None)
        assert skill_changed.action == "EDITED"
        assert "skill1" in skill_changed.uuids

    @pytest.mark.parametrize(
        "update_payload, expected_changes",
        [
            pytest.param(
                UpdateExperienceRequest(experience_title="New Title"),
                {"experience_title": "New Title"},
                id="title_only"
            ),
            pytest.param(
                UpdateExperienceRequest(timeline=TimelineUpdate(start="2022", end="2023")),
                {"timeline": Timeline(start="2022", end="2023")},
                id="timeline_only"
            ),
            pytest.param(
                UpdateExperienceRequest(company="New Co", location="New Loc"),
                {"company": "New Co", "location": "New Loc"},
                id="company_and_location"
            ),
            pytest.param(
                UpdateExperienceRequest(work_type=WorkType.UNSEEN_UNPAID.name, summary="New Sum"),
                {"work_type": WorkType.UNSEEN_UNPAID, "summary": "New Sum"},
                id="work_type_and_summary"
            ),
            pytest.param(
                UpdateExperienceRequest(top_skills=[SkillUpdate(UUID="skill2", preferredLabel="Skill Two New Label")]),
                {"top_skills": [{"UUID": "skill2", "preferredLabel": "Skill Two New Label"}]},
                id="top_skills_update"
            ),
            pytest.param(
                UpdateExperienceRequest(top_skills=[]),
                {"top_skills": []},
                id="top_skills_remove_all"
            ),
            pytest.param(
                UpdateExperienceRequest(top_skills=None),
                {"top_skills": []},
                id="top_skills_set_to_none"
            ),
        ]
    )
    @pytest.mark.asyncio
    async def test_update_fields_success_parameterized(self, mock_metrics_recorder, mock_metrics_service, update_payload, expected_changes):
        # GIVEN a user and session with an experience
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = "exp_to_update"

        # AND some skills available in the experience
        skill1 = _make_skill_entity("skill1", "Skill One")
        skill2 = _make_skill_entity("skill2", "Skill Two")
        # AND another skill in another experience
        skill3 = _make_skill_entity("skill3", "Skill Three")

        # AND an initial experience state
        initial_experience = _make_editable_experience_entity(exp_uuid, "Unedited Title", skills=[(0, skill1), (1, skill2)])
        exp_state = ExperienceState(dive_in_phase=DiveInPhase.PROCESSED, experience=initial_experience)

        # AND another unrelated experience
        other_experience = _make_editable_experience_entity("other_exp", "Other Exp", skills=[(0, skill3)])
        other_exp_state = ExperienceState(dive_in_phase=DiveInPhase.PROCESSED, experience=other_experience)

        director_state = ExploreExperiencesAgentDirectorState(
            session_id=session_id,
            experiences_state={exp_uuid: exp_state, "other_exp": other_exp_state},
            explored_experiences=[initial_experience],  # This is the one we will update
            current_experience_uuid=None,
            country_of_user=Country.UNSPECIFIED
        )
        app_state = ApplicationState.new_state(session_id)
        app_state.explore_experiences_director_state = director_state

        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN update_experience is called
        exp, dive_in_phase = await service.update_experience(user_id, session_id, exp_uuid, update_payload)

        # THEN the experience is updated and saved
        mock_metrics_recorder.save_state.assert_called_once()

        # AND the updated fields are correct
        for field, expected in expected_changes.items():
            actual = getattr(exp, field)
            if field == 'top_skills':
                actual_simple = [{'UUID': s.UUID, 'preferredLabel': s.preferredLabel} for _, s in actual]
                assert actual_simple == expected
            elif field == 'timeline':
                assert actual == expected.model_dump()
            else:
                assert actual == expected

        # AND some non-updated fields are unchanged
        if 'experience_title' not in expected_changes:
            assert exp.experience_title == initial_experience.experience_title
        if 'company' not in expected_changes:
            assert exp.company == initial_experience.company
        if 'top_skills' not in expected_changes:
            unedited_skills = [{'UUID': s.UUID, 'preferredLabel': s.preferredLabel} for _, s in initial_experience.top_skills]
            result_skills = [{'UUID': s.UUID, 'preferredLabel': s.preferredLabel} for _, s in exp.top_skills]
            assert result_skills == unedited_skills

        # AND the dive_in_phase is still PROCESSED
        assert dive_in_phase == DiveInPhase.PROCESSED

    @pytest.mark.asyncio
    async def test_not_found(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with NO matching experience
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, "other_uuid", "Other Experience")
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)
        update_payload = UpdateExperienceRequest(experience_title="Updated Title")

        # WHEN update_experience is called with a non-existent uuid
        # THEN it raises ExperienceNotFoundError
        with pytest.raises(ExperienceNotFoundError):
            await service.update_experience(user_id, session_id, exp_uuid, update_payload)

    @pytest.mark.asyncio
    async def test_recorder_get_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error on get_state
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)
        update_payload = UpdateExperienceRequest(experience_title="Updated Title")

        # WHEN update_experience is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.update_experience(user_id, session_id, exp_uuid, update_payload)
        assert error_info.value == given_error

    @pytest.mark.asyncio
    async def test_recorder_save_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error on save_state
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience", [])
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        given_error = Exception("Something went wrong saving")
        mock_metrics_recorder.save_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)
        update_payload = UpdateExperienceRequest(experience_title="Updated Title")

        # WHEN update_experience is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.update_experience(user_id, session_id, exp_uuid, update_payload)
        assert error_info.value == given_error


class TestDeleteExperience:
    @pytest.mark.asyncio
    async def test_success(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience")
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        mock_metrics_service.record_event = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN delete_experience is called
        await service.delete_experience(user_id, session_id, exp_uuid)

        # THEN the experience is marked as deleted
        for exp in app_state.explore_experiences_director_state.explored_experiences:
            if exp.uuid == exp_uuid:
                assert exp.deleted is True

        # AND the experience uuid should be still in the experience_state for future restore.
        assert exp_uuid in app_state.explore_experiences_director_state.experiences_state

        # AND save_state was called to persist changes
        mock_metrics_recorder.save_state.assert_called_once()

        # AND the metrics service was called once with the correct event
        mock_metrics_service.record_event.assert_awaited_once()
        called_event = mock_metrics_service.record_event.call_args.args[0]
        assert isinstance(called_event, ExperienceChangedEvent)
        assert called_event.action == "DELETED"

    @pytest.mark.asyncio
    async def test_not_found(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with NO matching experience
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, "other_uuid", "Other Experience")
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN delete_experience is called with a non-existent uuid
        # THEN it raises ExperienceNotFoundError
        with pytest.raises(ExperienceNotFoundError):
            await service.delete_experience(user_id, session_id, exp_uuid)

    @pytest.mark.asyncio
    async def test_recorder_get_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error on get_state
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN delete_experience is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.delete_experience(user_id, session_id, exp_uuid)
        assert error_info.value == given_error


class TestGetUneditedExperienceByUuid:
    @pytest.mark.asyncio
    async def test_success(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        skill = _make_skill_entity("skill1", "Skill One")
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience", [(0, skill)])
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experience_by_uuid is called
        exp, dive_in_phase = await service.get_unedited_experience_by_uuid(session_id, exp_uuid)

        # THEN it returns the expected experience
        assert exp.uuid == exp_uuid
        assert exp.experience_title == "Test Experience"
        assert exp.top_skills[0][1].UUID == "skill1"
        assert dive_in_phase == DiveInPhase.PROCESSED

    @pytest.mark.asyncio
    async def test_not_found(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with NO matching experience
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, "other_uuid", "Other Experience")
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experience_by_uuid is called with a non-existent uuid
        # THEN it raises ExperienceNotFoundError
        with pytest.raises(ExperienceNotFoundError):
            await service.get_unedited_experience_by_uuid(session_id, exp_uuid)

    @pytest.mark.asyncio
    async def test_recorder_get_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error on get_state
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experience_by_uuid is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.get_unedited_experience_by_uuid(session_id, exp_uuid)
        assert error_info.value == given_error


class TestGetAllUneditedExperiences:
    @pytest.mark.asyncio
    async def test_get_unedited_experiences(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with multiple experiences
        session_id = get_random_session_id()
        exp_uuid1 = get_random_printable_string(8)
        exp_uuid2 = get_random_printable_string(8)
        skill1 = _make_skill_entity("skill1", "Skill One")
        skill2 = _make_skill_entity("skill2", "Skill Two")
        app_state = ApplicationState.new_state(session_id)
        app_state.explore_experiences_director_state = ExploreExperiencesAgentDirectorState(
            session_id=session_id,
            experiences_state={
                exp_uuid1: ExperienceState(dive_in_phase=DiveInPhase.PROCESSED, experience=_make_experience_entity(exp_uuid1, "Experience One", [skill1])),
                exp_uuid2: ExperienceState(dive_in_phase=DiveInPhase.PROCESSED, experience=_make_experience_entity(exp_uuid2, "Experience Two", [skill2])),
            },
            explored_experiences=[
                _make_editable_experience_entity(exp_uuid1, "Experience One", [(0, skill1)]),
                _make_editable_experience_entity(exp_uuid2, "Experience Two", [(0, skill2)])
            ],
            current_experience_uuid=None,
            country_of_user=Country.UNSPECIFIED
        )
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experiences is called
        result = await service.get_unedited_experiences(session_id)

        # THEN it returns all experiences
        assert len(result) == 2
        assert result[0][0].uuid == exp_uuid1
        assert result[0][0].experience_title == "Experience One"
        assert result[0][0].top_skills[0].UUID == "skill1"
        assert result[0][1] == DiveInPhase.PROCESSED
        assert result[1][0].uuid == exp_uuid2
        assert result[1][0].experience_title == "Experience Two"
        assert result[1][0].top_skills[0].UUID == "skill2"
        assert result[1][1] == DiveInPhase.PROCESSED

    @pytest.mark.asyncio
    async def test_get_unedited_experiences_empty(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with no experiences
        session_id = get_random_session_id()
        app_state = ApplicationState.new_state(session_id)
        app_state.explore_experiences_director_state = ExploreExperiencesAgentDirectorState(
            session_id=session_id,
            experiences_state={},
            explored_experiences=[],
            current_experience_uuid=None,
            country_of_user=Country.UNSPECIFIED
        )
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experiences is called
        result = await service.get_unedited_experiences(session_id)

        # THEN it returns an empty list
        assert result == []

    @pytest.mark.asyncio
    async def test_get_unedited_experiences_recorder_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error
        session_id = get_random_session_id()
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN get_unedited_experiences is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.get_unedited_experiences(session_id)
        assert error_info.value == given_error


class TestRestoreDeletedExperience:
    @pytest.mark.asyncio
    async def test_restore_deleted_experience(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience that was deleted
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience")

        # Move the explored experience to the deleted experiences
        app_state.explore_experiences_director_state.deleted_experiences = app_state.explore_experiences_director_state.explored_experiences
        app_state.explore_experiences_director_state.explored_experiences = []

        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        mock_metrics_service.record_event = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN restore_deleted_experience is called
        result_exp, result_phase = await service.restore_deleted_experience(user_id, session_id, exp_uuid)

        # AND save_state was called to persist changes
        mock_metrics_recorder.save_state.assert_called_once()

        # AND the correct experience and phase are returned
        assert result_exp.uuid == exp_uuid
        assert result_phase == DiveInPhase.PROCESSED

        # THEN the experience is moved back to explored experiences
        assert len(app_state.explore_experiences_director_state.explored_experiences) == 1
        assert len(app_state.explore_experiences_director_state.deleted_experiences) == 0

        # AND metrics service recorded a RESTORED ExperienceChangedEvent
        mock_metrics_service.record_event.assert_awaited_once()
        called_event = mock_metrics_service.record_event.call_args.args[0]
        assert isinstance(called_event, ExperienceChangedEvent)
        assert called_event.action == "RESTORED"


    @pytest.mark.asyncio
    async def test_restore_not_deleted_experience(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience that was not deleted
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience") # app state will have the experience in explored experiences
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN restore_deleted_experience is called
        # THEN it raises ExperienceNotFoundError
        with pytest.raises(ExperienceNotFoundError):
            await service.restore_deleted_experience(user_id, session_id, exp_uuid)

        # AND save_state was not called
        mock_metrics_recorder.save_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_restore_not_found(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with NO matching experience in deleted state
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, "other_uuid", "Other Experience")
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN restore_deleted_experience is called with a non-existent uuid
        # THEN it raises ExperienceNotFoundError
        with pytest.raises(ExperienceNotFoundError):
            await service.restore_deleted_experience(user_id, session_id, exp_uuid)

        # AND save_state was not called
        mock_metrics_recorder.save_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_recorder_get_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN the metrics recorder will throw an error on get_state
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        given_error = Exception("Something went wrong")
        mock_metrics_recorder.get_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)
        # WHEN restore_deleted_experience is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.restore_deleted_experience(user_id, session_id, exp_uuid)
        assert error_info.value == given_error

    @pytest.mark.asyncio
    async def test_recorder_save_state_throws_error(self, mock_metrics_recorder, mock_metrics_service):
        # GIVEN a user and session with an experience that was not deleted
        user_id = get_random_user_id()
        session_id = get_random_session_id()
        exp_uuid = get_random_printable_string(8)
        app_state = _make_state_with_experience(session_id, exp_uuid, "Test Experience")
        app_state.explore_experiences_director_state.deleted_experiences = app_state.explore_experiences_director_state.explored_experiences
        mock_metrics_recorder.get_state = AsyncMock(return_value=app_state)
        mock_metrics_recorder.save_state = AsyncMock()

        # AND save state will throw an error
        given_error = Exception("Something went wrong saving")
        mock_metrics_recorder.save_state = AsyncMock(side_effect=given_error)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN restore_deleted_experience is called
        # THEN the error is propagated
        with pytest.raises(Exception) as error_info:
            await service.restore_deleted_experience(user_id, session_id, exp_uuid)
        assert error_info.value == given_error


WASHING_CARS = "Washing cars at a garage"


def _make_flow_app_state(session_id: int, *, skill_linking_status: str = "PENDING") -> ApplicationState:
    """A session that runs a conversation flow, with one experience ready for background skill linking."""
    app_state = ApplicationState.new_state(session_id)
    app_state.explore_experiences_director_state.country_of_user = Country.KENYA
    flow_state = make_state(make_bundle(), session_id=session_id,
                            experiences=[make_experience(WASHING_CARS, WAGED, status="COMPLETE")])
    flow_state.experiences[0].skill_linking_status = skill_linking_status
    app_state.conversation_flow_state = flow_state
    project_to_explore_state(flow_state, app_state.explore_experiences_director_state)
    return app_state


async def _run_turn(store: InMemoryApplicationStateStore,
                    state: ApplicationState,
                    record_answer: Callable[[ConversationFlowExperience], None]) -> None:
    """Record an answer about the only experience of ``state``, then project and save as a conversation turn does."""
    flow_state = state.conversation_flow_state
    flow_state_before = flow_state.snapshot()
    record_answer(flow_state.experiences[0])
    project_to_explore_state(flow_state, state.explore_experiences_director_state)
    await store.save_state(state)
    await store.update_state(state.session_id, [diff_flow_state(flow_state_before, flow_state)])


class TestEditingAnExperienceDuringAConversationFlow:
    """An edit made while the conversation is still running must outlive the turns that follow it."""

    @staticmethod
    async def _given_service(metrics_service, *, skill_linking_status: str = "NOT_READY", top_skills=None):
        """A service over a real in-memory store that holds a session with one experience."""
        session_id = get_random_session_id()
        state = _make_flow_app_state(session_id, skill_linking_status=skill_linking_status)
        state.conversation_flow_state.experiences[0].top_skills = top_skills or []
        project_to_explore_state(state.conversation_flow_state, state.explore_experiences_director_state)
        store = InMemoryApplicationStateStore()
        await store.save_state(state)
        recorder = ApplicationStateMetricsRecorder(application_state_manager=ApplicationStateManager(store=store),
                                                   metrics_service=metrics_service)
        service = ExperienceService(application_state_metrics_recorder=recorder, metrics_service=metrics_service)
        return service, store, session_id, state.conversation_flow_state.experiences[0].uuid

    @pytest.mark.asyncio
    async def test_the_next_turn_keeps_the_edited_fields_and_updates_the_others(self, mock_metrics_service):
        # GIVEN a session whose person edited the title, the company, the dates and the type of an experience
        service, given_store, given_session_id, given_uuid = await self._given_service(mock_metrics_service)
        await service.update_experience(get_random_user_id(), given_session_id, given_uuid, UpdateExperienceRequest(
            experience_title="Car detailer",
            company="Shine Garage",
            timeline=TimelineUpdate(start="2019", end="2021"),
            work_type=WorkType.UNSEEN_UNPAID.name,
            top_skills=[],  # the edit form always sends the skills, also when there are none yet
        ))

        # WHEN the next turn records another task and another location
        def _record_answer(experience: ConversationFlowExperience):
            experience.responsibilities.append("I cleaned the seats")
            experience.location = "Kisumu"

        await _run_turn(given_store, await given_store.get_state(given_session_id), _record_answer)

        # THEN expect the edited fields to be as the person left them
        actual_experience, _ = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert actual_experience.experience_title == "Car detailer"
        assert actual_experience.company == "Shine Garage"
        assert actual_experience.timeline == Timeline(start="2019", end="2021")
        assert actual_experience.work_type == WorkType.UNSEEN_UNPAID
        # AND expect what the turn recorded to have reached the fields they did not edit
        assert actual_experience.responsibilities.responsibilities == ["I cleaned the seats"]
        assert actual_experience.location == "Kisumu"
        # AND expect the unedited experience to still be the one the conversation recorded
        actual_unedited, _ = await service.get_unedited_experience_by_uuid(given_session_id, given_uuid)
        assert actual_unedited.experience_title == WASHING_CARS
        assert actual_unedited.company is None

    @pytest.mark.asyncio
    async def test_the_next_turn_keeps_the_edited_skills(self, mock_metrics_service):
        # GIVEN a session with a linked experience, whose person removed one skill and renamed the other
        given_removed_skill = _make_skill_entity("skill-1", "clean vehicles")
        given_renamed_skill = _make_skill_entity("skill-2", "handle money")
        service, given_store, given_session_id, given_uuid = await self._given_service(
            mock_metrics_service, skill_linking_status="LINKED", top_skills=[given_removed_skill, given_renamed_skill])
        await service.update_experience(get_random_user_id(), given_session_id, given_uuid, UpdateExperienceRequest(
            top_skills=[SkillUpdate(UUID=given_renamed_skill.UUID, preferredLabel="take payments")]))

        # WHEN the next turn records another task
        await _run_turn(given_store, await given_store.get_state(given_session_id),
                        lambda experience: experience.responsibilities.append("I cleaned the seats"))

        # THEN expect the skills as the person left them, with the removed one still there to add back
        actual_experience, _ = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert [skill.preferredLabel for _, skill in actual_experience.top_skills] == ["take payments"]
        assert [skill.UUID for _, skill in actual_experience.remaining_skills] == [given_removed_skill.UUID]

    @pytest.mark.asyncio
    async def test_an_edit_made_before_the_skills_are_linked_is_kept_while_and_after_linking(self, mock_metrics_service):
        # GIVEN a session whose person edited the title of an experience that has no skills yet
        service, given_store, given_session_id, given_uuid = await self._given_service(mock_metrics_service)
        given_user_id = get_random_user_id()
        await service.update_experience(given_user_id, given_session_id, given_uuid,
                                        UpdateExperienceRequest(experience_title="Car detailer", top_skills=[]))

        # WHEN the next turn leaves the experience to background linking
        def _leave_to_linking(experience: ConversationFlowExperience):
            experience.skill_linking_status = "PENDING"

        await _run_turn(given_store, await given_store.get_state(given_session_id), _leave_to_linking)

        # THEN expect the edited title while its skills are being linked
        actual_experience, actual_phase = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert actual_phase == DiveInPhase.LINKING_RANKING
        assert actual_experience.experience_title == "Car detailer"

        # AND when the skills are linked
        await service.link_pending_skills(given_user_id, given_session_id, FakeSkillLinker())

        # THEN expect the edited title and the linked skills
        actual_experience, actual_phase = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert actual_phase == DiveInPhase.PROCESSED
        assert actual_experience.experience_title == "Car detailer"
        assert [skill.preferredLabel for _, skill in actual_experience.top_skills] == [f"top skill of {WASHING_CARS}"]

    @pytest.mark.asyncio
    async def test_an_edit_made_while_a_turn_is_running_is_back_after_the_next_turn(self, mock_metrics_service):
        # GIVEN a turn that loaded its state before the person edited the title
        service, given_store, given_session_id, given_uuid = await self._given_service(mock_metrics_service)
        given_turn_state = (await given_store.get_state(given_session_id)).model_copy(deep=True)
        await service.update_experience(get_random_user_id(), given_session_id, given_uuid,
                                        UpdateExperienceRequest(experience_title="Car detailer"))

        # WHEN that turn is saved, and another one follows
        await _run_turn(given_store, given_turn_state,
                        lambda experience: experience.responsibilities.append("I cleaned the seats"))
        await _run_turn(given_store, await given_store.get_state(given_session_id),
                        lambda experience: experience.responsibilities.append("I washed the windows"))

        # THEN expect both answers and the edited title
        actual_experience, _ = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert actual_experience.experience_title == "Car detailer"
        assert actual_experience.responsibilities.responsibilities == ["I cleaned the seats", "I washed the windows"]

    @pytest.mark.asyncio
    async def test_an_experience_restored_to_its_original_follows_the_conversation_again(self, mock_metrics_service):
        # GIVEN a session whose person edited an experience and then put every field back to the original
        service, given_store, given_session_id, given_uuid = await self._given_service(mock_metrics_service)
        given_user_id = get_random_user_id()
        await service.update_experience(given_user_id, given_session_id, given_uuid, UpdateExperienceRequest(
            experience_title="Car detailer", company="Shine Garage"))
        await service.update_experience(given_user_id, given_session_id, given_uuid, UpdateExperienceRequest(
            experience_title=WASHING_CARS, timeline=TimelineUpdate(start=None, end=None), company=None, location=None,
            work_type=WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT.name, summary=None, top_skills=[]))

        # WHEN the next turn records the company
        def _record_company(experience: ConversationFlowExperience):
            experience.company = "City Garage"

        await _run_turn(given_store, await given_store.get_state(given_session_id), _record_company)

        # THEN expect the original title and the company the conversation recorded
        actual_experience, _ = (await service.get_experiences_by_session_id(given_session_id))[0]
        assert actual_experience.experience_title == WASHING_CARS
        assert actual_experience.company == "City Garage"


class TestExperiencesOfAConversationFlowThatLinksInTheBackground:
    @pytest.mark.asyncio
    async def test_pending_experience_is_returned_with_linking_ranking_phase(self, mock_metrics_recorder,
                                                                             mock_metrics_service):
        # GIVEN a session with an experience still waiting on background skill linking
        session_id = get_random_session_id()
        given_state = _make_flow_app_state(session_id)
        mock_metrics_recorder.get_state = AsyncMock(return_value=given_state)
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN its experiences are fetched
        actual = await service.get_experiences_by_session_id(session_id)

        # THEN expect the experience to be returned once with LINKING_RANKING phase
        assert len(actual) == 1
        actual_experience, actual_phase = actual[0]
        assert actual_experience.experience_title == WASHING_CARS
        assert actual_phase == DiveInPhase.LINKING_RANKING

    @pytest.mark.asyncio
    async def test_the_experiences_show_the_skills_linked_in_the_background(self, mock_metrics_recorder,
                                                                            mock_metrics_service):
        # GIVEN a session whose experience was linked in conversation_flow_state before the next turn
        session_id = get_random_session_id()
        given_state = _make_flow_app_state(session_id)
        given_skill = a_skill("washing vehicles")
        given_state.conversation_flow_state.experiences[0].skill_linking_status = "LINKED"
        given_state.conversation_flow_state.experiences[0].top_skills = [given_skill]
        mock_metrics_recorder.get_state = AsyncMock(return_value=given_state)
        mock_metrics_recorder.save_state = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN its experiences are fetched
        actual = await service.get_experiences_by_session_id(session_id)

        # THEN expect the experience to come back PROCESSED with the background-linked skills
        assert len(actual) == 1
        actual_experience, actual_phase = actual[0]
        assert actual_experience.experience_title == WASHING_CARS
        assert actual_phase == DiveInPhase.PROCESSED
        assert [skill.preferredLabel for _, skill in actual_experience.top_skills] == [given_skill.preferredLabel]
        # AND expect save_state not to have been called
        mock_metrics_recorder.save_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_renaming_a_skill_linked_in_the_background_keeps_the_original(self, mock_metrics_recorder,
                                                                                mock_metrics_service):
        # GIVEN a session whose experience was linked in conversation_flow_state before the next turn
        session_id = get_random_session_id()
        given_state = _make_flow_app_state(session_id)
        given_skill = a_skill("washing vehicles")
        given_experience = given_state.conversation_flow_state.experiences[0]
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [given_skill]
        mock_metrics_recorder.get_state = AsyncMock(return_value=given_state)
        mock_metrics_recorder.update_state = AsyncMock(return_value=[True])
        mock_metrics_recorder.save_state = AsyncMock()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN the user renames the skill
        actual_edited, _ = await service.update_experience(
            get_random_user_id(), session_id, given_experience.uuid,
            UpdateExperienceRequest(top_skills=[SkillUpdate(UUID=given_skill.UUID, preferredLabel="car washing")]))

        # THEN expect the experience to have the new name
        assert [skill.preferredLabel for _, skill in actual_edited.top_skills] == ["car washing"]
        # AND expect the unedited experience to keep the original one
        actual_unedited, _ = await service.get_unedited_experience_by_uuid(session_id, given_experience.uuid)
        assert [skill.preferredLabel for skill in actual_unedited.top_skills] == ["washing vehicles"]

    @pytest.mark.asyncio
    async def test_linking_uses_update_state_without_calling_save_state(self, mock_metrics_recorder,
                                                                        mock_metrics_service):
        # GIVEN a session with one experience ready for background skill linking
        session_id = get_random_session_id()
        given_state = _make_flow_app_state(session_id)
        mock_metrics_recorder.get_state = AsyncMock(return_value=given_state)
        mock_metrics_recorder.save_state = AsyncMock()
        mock_metrics_recorder.update_state = AsyncMock(return_value=[True])
        given_linker = FakeSkillLinker()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN background skill linking runs
        await service.link_pending_skills(get_random_user_id(), session_id, given_linker)

        # THEN expect it to have been linked for the user's country
        assert [call.experience_title for call in given_linker.calls] == [WASHING_CARS]
        assert given_linker.calls[0].country_of_interest == Country.KENYA
        # AND expect targeted update_state to have been called (claim + flow linked + explore updates), never save_state
        assert mock_metrics_recorder.update_state.await_count == 3
        mock_metrics_recorder.save_state.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("given_retry_exhausted, expected_calls", [(False, []), (True, [WASHING_CARS])])
    async def test_links_an_exhausted_experience_only_when_asked_to(self, mock_metrics_recorder, mock_metrics_service,
                                                                    given_retry_exhausted, expected_calls):
        # GIVEN a session with an experience that used up its linking attempts
        session_id = get_random_session_id()
        given_state = _make_flow_app_state(session_id)
        given_state.conversation_flow_state.experiences[0].linking_attempts = MAX_LINKING_ATTEMPTS
        mock_metrics_recorder.get_state = AsyncMock(return_value=given_state)
        mock_metrics_recorder.update_state = AsyncMock(return_value=[True])
        given_linker = FakeSkillLinker()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN background skill linking runs
        await service.link_pending_skills(get_random_user_id(), session_id, given_linker,
                                          retry_exhausted=given_retry_exhausted)

        # THEN expect the linker to run only for a retry the user asked for
        assert [call.experience_title for call in given_linker.calls] == expected_calls

    @pytest.mark.asyncio
    async def test_linking_persists_explore_state_and_records_explored_metric(self, mock_metrics_service):
        # GIVEN a real in-memory store with a flow session whose experience is projected as LINKING_RANKING
        given_user_id = get_random_user_id()
        given_session_id = get_random_session_id()
        given_store = InMemoryApplicationStateStore()
        given_state = _make_flow_app_state(given_session_id)
        exp_uuid = given_state.conversation_flow_state.experiences[0].uuid
        await given_store.save_state(given_state)
        given_store.save_state = AsyncMock(side_effect=AssertionError("save_state must not be called"))

        given_recorder = ApplicationStateMetricsRecorder(
            application_state_manager=ApplicationStateManager(store=given_store),
            metrics_service=mock_metrics_service,
        )
        service = ExperienceService(application_state_metrics_recorder=given_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN background skill linking runs
        actual_result = await service.link_pending_skills(given_user_id, given_session_id, FakeSkillLinker())

        # THEN expect the experience to be reported as linked
        assert actual_result.linked_uuids == (exp_uuid,)
        # AND expect the stored explore state to be updated directly (no read-time sync or next turn needed)
        actual_stored = await given_store.get_state(given_session_id)
        actual_explore = actual_stored.explore_experiences_director_state
        assert actual_explore.experiences_state[exp_uuid].dive_in_phase == DiveInPhase.PROCESSED
        assert len(actual_explore.explored_experiences) == 1
        assert actual_explore.explored_experiences[0].uuid == exp_uuid
        assert [s.preferredLabel for _, s in actual_explore.explored_experiences[0].top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]
        # AND expect ExperienceExploredEvent to have been recorded
        mock_metrics_service.record_event.assert_awaited_once()
        actual_event = mock_metrics_service.record_event.await_args.args[0]
        assert isinstance(actual_event, ExperienceExploredEvent)
        assert actual_event.user_id == given_user_id
        assert actual_event.session_id == given_session_id
        assert actual_event.experience_count == 1
        assert actual_event.experiences_by_work_type == {WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT.name: 1}

    @pytest.mark.asyncio
    async def test_linking_a_session_that_runs_no_conversation_flow_does_nothing(self, mock_metrics_recorder,
                                                                                 mock_metrics_service):
        # GIVEN a session of the legacy flow
        session_id = get_random_session_id()
        mock_metrics_recorder.get_state = AsyncMock(return_value=ApplicationState.new_state(session_id))
        mock_metrics_recorder.update_state = AsyncMock()
        given_linker = FakeSkillLinker()
        service = ExperienceService(application_state_metrics_recorder=mock_metrics_recorder,
                                    metrics_service=mock_metrics_service)

        # WHEN background skill linking runs
        await service.link_pending_skills(get_random_user_id(), session_id, given_linker)

        # THEN expect nothing to have been linked or updated
        assert not given_linker.calls
        mock_metrics_recorder.update_state.assert_not_called()

    @pytest.mark.asyncio
    async def test_restoring_deleted_experience_preserves_skills_linked_while_deleted(self, mock_metrics_service):
        # GIVEN a real in-memory store with a flow session whose experience is NOT_READY (so projected as PROCESSED)
        given_user_id = get_random_user_id()
        given_session_id = get_random_session_id()
        given_store = InMemoryApplicationStateStore()
        given_state = _make_flow_app_state(given_session_id, skill_linking_status="NOT_READY")
        given_exp_uuid = given_state.conversation_flow_state.experiences[0].uuid
        await given_store.save_state(given_state)

        given_recorder = ApplicationStateMetricsRecorder(
            application_state_manager=ApplicationStateManager(store=given_store),
            metrics_service=mock_metrics_service,
        )
        service = ExperienceService(
            application_state_metrics_recorder=given_recorder,
            metrics_service=mock_metrics_service,
        )

        # STEP 1: delete the experience while it is NOT_READY (before skills are linked)
        await service.delete_experience(given_user_id, given_session_id, given_exp_uuid)

        # STEP 2: mark the experience PENDING and link skills in conversation_flow_state
        before_flow = (await given_store.get_state(given_session_id)).conversation_flow_state
        after_flow = before_flow.model_copy(deep=True)
        after_flow.experiences[0].skill_linking_status = "PENDING"
        pending_update = diff_flow_state(before_flow, after_flow)
        await given_store.update_state(given_session_id, [pending_update])
        given_linker = FakeSkillLinker()
        await service.link_pending_skills(given_user_id, given_session_id, given_linker)

        # STEP 3: get_deleted_experiences_by_session_id returns the linked skills
        actual_deleted = await service.get_deleted_experiences_by_session_id(given_session_id)
        assert len(actual_deleted) == 1
        actual_deleted_exp, actual_deleted_phase = actual_deleted[0]
        assert actual_deleted_exp.uuid == given_exp_uuid
        assert actual_deleted_phase == DiveInPhase.PROCESSED
        assert [skill.preferredLabel for _, skill in actual_deleted_exp.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]

        # STEP 4: restore_deleted_experience saves and returns the linked skills
        actual_restored_exp, actual_restored_phase = await service.restore_deleted_experience(
            given_user_id, given_session_id, given_exp_uuid
        )
        assert actual_restored_exp.uuid == given_exp_uuid
        assert actual_restored_phase == DiveInPhase.PROCESSED
        assert [skill.preferredLabel for _, skill in actual_restored_exp.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]

        # AND subsequent get_experiences_by_session_id still returns the linked skills
        actual_experiences = await service.get_experiences_by_session_id(given_session_id)
        assert len(actual_experiences) == 1
        actual_exp, actual_phase = actual_experiences[0]
        assert actual_exp.uuid == given_exp_uuid
        assert actual_phase == DiveInPhase.PROCESSED
        assert [skill.preferredLabel for _, skill in actual_exp.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]

    @pytest.mark.asyncio
    async def test_restoring_deleted_experience_preserves_cleared_top_skills(self, mock_metrics_service):
        # GIVEN a real in-memory store with a flow session whose experience already finished skill linking
        given_user_id = get_random_user_id()
        given_session_id = get_random_session_id()
        given_store = InMemoryApplicationStateStore()
        given_state = _make_flow_app_state(given_session_id, skill_linking_status="LINKED")
        given_skill = a_skill("clean vehicles")
        given_state.conversation_flow_state.experiences[0].top_skills = [given_skill]
        given_exp_uuid = given_state.conversation_flow_state.experiences[0].uuid
        project_to_explore_state(given_state.conversation_flow_state, given_state.explore_experiences_director_state)
        await given_store.save_state(given_state)

        given_recorder = ApplicationStateMetricsRecorder(
            application_state_manager=ApplicationStateManager(store=given_store),
            metrics_service=mock_metrics_service,
        )
        service = ExperienceService(
            application_state_metrics_recorder=given_recorder,
            metrics_service=mock_metrics_service,
        )

        # STEP 1: user clears top_skills (moving them into remaining_skills) and deletes the experience
        await service.update_experience(
            given_user_id,
            given_session_id,
            given_exp_uuid,
            UpdateExperienceRequest(top_skills=[]),
        )
        await service.delete_experience(given_user_id, given_session_id, given_exp_uuid)

        # STEP 2: get_deleted_experiences_by_session_id preserves the cleared top_skills
        actual_deleted = await service.get_deleted_experiences_by_session_id(given_session_id)
        assert len(actual_deleted) == 1
        actual_deleted_exp, actual_deleted_phase = actual_deleted[0]
        assert actual_deleted_exp.uuid == given_exp_uuid
        assert actual_deleted_phase == DiveInPhase.PROCESSED
        assert actual_deleted_exp.top_skills == []
        assert [skill.preferredLabel for _, skill in actual_deleted_exp.remaining_skills] == [given_skill.preferredLabel]

        # STEP 3: restore_deleted_experience preserves the cleared top_skills
        actual_restored_exp, actual_restored_phase = await service.restore_deleted_experience(
            given_user_id, given_session_id, given_exp_uuid
        )
        assert actual_restored_exp.uuid == given_exp_uuid
        assert actual_restored_phase == DiveInPhase.PROCESSED
        assert actual_restored_exp.top_skills == []
        assert [skill.preferredLabel for _, skill in actual_restored_exp.remaining_skills] == [given_skill.preferredLabel]
