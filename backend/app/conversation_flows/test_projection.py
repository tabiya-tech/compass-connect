# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the projection of the harness's experiences into the explore-experiences state.

Everything downstream of the conversation (the Skills Report, ``GET /experiences``, the sidebar, the
metrics recorder) reads that state, so what these tests assert is what those modules will see.
"""
from datetime import datetime, timezone

import pytest

from app.agent.experience.timeline import Timeline
from app.agent.experience.work_type import WorkType
from app.agent.explore_experiences_agent_director import (
    ConversationPhase,
    DiveInPhase,
    ExploreExperiencesAgentDirectorState,
)
from app.conversation_flows._test_agent_doubles import FakeLinkedSkillsRepository, a_skill
from app.conversation_flows.linked_skills_repository import LinkedSkills
from app.conversation_flows.projection import merge_and_project_linked_skills, project_to_explore_state
from app.conversation_flows.stages._test_fixtures import SELF, WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.state import ConversationFlowState
from app.countries import Country

SESSION_ID = 1
WASHING_CARS = "Washing cars at a garage"
SELLING_TOMATOES = "Selling tomatoes at the market"


def _given_explore_state() -> ExploreExperiencesAgentDirectorState:
    return ExploreExperiencesAgentDirectorState(session_id=SESSION_ID, country_of_user=Country.KENYA)


def _given_flow_state(*experiences) -> ConversationFlowState:
    return make_state(make_bundle(), session_id=SESSION_ID, experiences=list(experiences))


class TestProjectToExploreState:
    """Tests for writing the harness ledger into the state the rest of the backend reads."""

    def test_an_experience_becomes_a_processed_experience_entity(self):
        # GIVEN a harness session with one linked experience
        given_flow_state = _given_flow_state(
            make_experience(WASHING_CARS, WAGED, responsibilities=["I cleaned the seats", "I washed the windows"]))
        given_flow_state.experiences[0].normalized_title = "Car washer"
        given_flow_state.experiences[0].questions_and_answers = [("What work have you done?", "I washed cars")]
        given_flow_state.experiences[0].top_skills = [a_skill("clean vehicles")]
        given_flow_state.experiences[0].remaining_skills = [a_skill("handle customer complaints")]
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect an entity the rest of the backend can read, marked as fully explored
        actual_uuid = given_flow_state.experiences[0].uuid
        actual_state = given_explore_state.experiences_state[actual_uuid]
        assert actual_state.dive_in_phase == DiveInPhase.PROCESSED
        actual_entity = actual_state.experience
        assert actual_entity.experience_title == WASHING_CARS
        assert actual_entity.normalized_experience_title == "Car washer"
        assert actual_entity.work_type == WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT
        assert actual_entity.responsibilities.responsibilities == ["I cleaned the seats", "I washed the windows"]
        assert actual_entity.questions_and_answers == [("What work have you done?", "I washed cars")]
        assert [skill.preferredLabel for skill in actual_entity.top_skills] == ["clean vehicles"]

        # AND expect it among the explored experiences, with its skills indexed for editing
        assert len(given_explore_state.explored_experiences) == 1
        actual_explored = given_explore_state.explored_experiences[0]
        assert actual_explored.uuid == actual_uuid
        assert actual_explored.top_skills[0][0] == 0
        assert actual_explored.top_skills[0][1].preferredLabel == "clean vehicles"

    def test_an_experience_type_the_backend_has_no_work_type_for_is_projected_without_one(self):
        # GIVEN a harness session with an experience of a type the backend's WorkType does not declare
        given_flow_state = _given_flow_state(make_experience(SELLING_TOMATOES, SELF))
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect no work type rather than a wrong one
        assert given_explore_state.explored_experiences[0].work_type is None

    def test_an_experience_without_a_timeline_is_projected_with_an_empty_one(self):
        # GIVEN a harness session with an experience whose timeline was never given
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect an empty timeline, as the legacy flow stores it, rather than none
        # (the frontend reads timeline.start and timeline.end)
        assert given_explore_state.explored_experiences[0].timeline == Timeline(start=None, end=None)

    def test_an_experience_with_a_timeline_is_projected_with_it_as_the_start(self):
        # GIVEN a harness session with an experience whose timeline was given as free text
        given_experience = make_experience(WASHING_CARS, WAGED)
        given_experience.timeline = "2019 to 2021"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the free text kept as the start of the timeline
        assert given_explore_state.explored_experiences[0].timeline == Timeline(start="2019 to 2021", end=None)

    def test_the_conversation_phase_moves_to_dive_in_once_there_is_an_experience(self):
        # GIVEN a harness session that has not collected anything yet
        given_flow_state = _given_flow_state()
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the phase to be left where it was
        assert given_explore_state.conversation_phase == ConversationPhase.COLLECT_EXPERIENCES

        # WHEN the person reports an experience and it is projected again
        given_flow_state.experiences.append(make_experience(WASHING_CARS, WAGED))
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the phase to have moved on
        assert given_explore_state.conversation_phase == ConversationPhase.DIVE_IN

    def test_projecting_the_same_experience_again_refreshes_it_instead_of_adding_it_twice(self):
        # GIVEN a harness session with one experience that has been projected once
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # WHEN the person says more about it and it is projected again
        given_flow_state.experiences[0].responsibilities.append("I cleaned the seats")
        given_flow_state.experiences[0].top_skills = [a_skill("clean vehicles")]
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect one entry, holding the newer answer
        assert len(given_explore_state.explored_experiences) == 1
        assert len(given_explore_state.experiences_state) == 1
        assert given_explore_state.explored_experiences[0].responsibilities.responsibilities == ["I cleaned the seats"]
        assert len(given_explore_state.explored_experiences[0].top_skills) == 1

    def test_an_experience_the_person_deleted_is_not_brought_back(self):
        # GIVEN a harness session with two experiences, both projected
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED),
                                             make_experience(SELLING_TOMATOES, SELF))
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND the person deleted the first one through the experiences API
        deleted = given_explore_state.explored_experiences[0]
        given_explore_state.explored_experiences = given_explore_state.explored_experiences[1:]
        given_explore_state.deleted_experiences.append(deleted)

        # WHEN a later turn projects the harness ledger again
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the deleted experience to stay deleted
        assert [experience.experience_title for experience in given_explore_state.explored_experiences] == [
            SELLING_TOMATOES]
        assert [experience.experience_title for experience in given_explore_state.deleted_experiences] == [
            WASHING_CARS]

    def test_an_experience_merged_into_another_one_is_removed(self):
        # GIVEN a harness session with two experiences, both projected
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED),
                                             make_experience(SELLING_TOMATOES, SELF))
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        given_merged_uuid = given_flow_state.experiences[0].uuid

        # WHEN a later turn merges the first experience into the second, and the ledger is projected again
        given_flow_state.experiences = given_flow_state.experiences[1:]
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect only the experience that is left, so the Skills Report does not show the merged one twice
        assert [experience.experience_title for experience in given_explore_state.explored_experiences] == [
            SELLING_TOMATOES]
        assert given_merged_uuid not in given_explore_state.experiences_state

    def test_a_state_saved_before_explored_experiences_existed_is_projected_into(self):
        # GIVEN an explore state from before the explored_experiences field existed
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_explore_state = _given_explore_state()
        given_explore_state.explored_experiences = None

        # WHEN the harness projects into it
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the experience to land in it, rather than the projection failing
        assert [experience.experience_title for experience in given_explore_state.explored_experiences] == [
            WASHING_CARS]


class TestMergeAndProjectLinkedSkills:
    """Tests for taking in the skills a link request found, and projecting them for every reader."""

    @pytest.mark.asyncio
    async def test_skills_applied_are_projected(self):
        # GIVEN a harness session with an experience the frontend's link request has linked
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_experience = given_flow_state.experiences[0]
        given_linked = LinkedSkills(session_id=SESSION_ID, experience_id=given_experience.experience_id,
                                    experience_uuid=given_experience.uuid, linked_at=datetime.now(timezone.utc),
                                    top_skills=[a_skill("clean vehicles")])
        given_explore_state = _given_explore_state()

        # WHEN its skills are merged and projected
        actual_done_with = await merge_and_project_linked_skills(given_flow_state, given_explore_state,
                                                                 FakeLinkedSkillsRepository([given_linked]))

        # THEN expect the projected experience to have the skills
        actual_entity = given_explore_state.experiences_state[given_experience.uuid].experience
        assert actual_entity.top_skills == given_linked.top_skills
        # AND expect the row to be done with
        assert actual_done_with == [given_linked.experience_id]

    @pytest.mark.asyncio
    async def test_a_row_that_is_not_applied_does_not_overwrite_saved_edits(self):
        # GIVEN a finished interview whose experience was linked by the closing turn, and projected
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED, skills_linked=True))
        given_experience = given_flow_state.experiences[0]
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        # AND an edit the user saved since
        given_edited_title = "Car washer at a busy garage"
        given_explore_state.explored_experiences[0].experience_title = given_edited_title
        # AND a link request's result that arrived after the interview ended
        given_late = LinkedSkills(session_id=SESSION_ID, experience_id=given_experience.experience_id,
                                  experience_uuid=given_experience.uuid, linked_at=datetime.now(timezone.utc),
                                  top_skills=[a_skill("late skill")])

        # WHEN the experiences are read, which merges and projects
        actual_done_with = await merge_and_project_linked_skills(given_flow_state, given_explore_state,
                                                                 FakeLinkedSkillsRepository([given_late]))

        # THEN expect the saved edit to still be there
        assert given_explore_state.explored_experiences[0].experience_title == given_edited_title
        # AND expect the late row to be done with all the same
        assert actual_done_with == [given_late.experience_id]
