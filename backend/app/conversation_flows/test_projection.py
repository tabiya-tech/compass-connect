# pylint: disable=missing-function-docstring  # test names describe each test
"""
Tests for the projection of the harness's experiences into the explore-experiences state.

Everything downstream of the conversation (the Skills Report, ``GET /experiences``, the sidebar, the
metrics recorder) reads that state, so what these tests assert is what those modules will see.
"""
from app.agent.experience.timeline import Timeline
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.experience.work_type import WorkType
from app.agent.explore_experiences_agent_director import (
    ConversationPhase,
    DiveInPhase,
    ExploreExperiencesAgentDirectorState,
)
from app.conversation_flows._test_agent_doubles import a_skill
from app.conversation_flows.projection import project_to_explore_state, sync_linked_skills_to_explore_state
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

    def test_a_pending_experience_is_projected_as_linking_ranking_and_not_in_explored_experiences(self):
        # GIVEN a harness session with an experience waiting on background skill linking
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "PENDING"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()

        # WHEN it is projected
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect experiences_state to mark it LINKING_RANKING and explored_experiences to omit it
        assert given_explore_state.experiences_state[given_experience.uuid].dive_in_phase == DiveInPhase.LINKING_RANKING
        assert given_explore_state.explored_experiences == []

    def test_an_experience_that_transitions_to_pending_is_removed_from_explored_experiences(self):
        # GIVEN an experience projected while NOT_READY (so it was in explored_experiences)
        given_experience = make_experience(WASHING_CARS, WAGED)
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        assert len(given_explore_state.explored_experiences) == 1

        # WHEN the experience becomes PENDING for background skill linking and is projected again
        given_experience.skill_linking_status = "PENDING"
        project_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect it to move to LINKING_RANKING and leave explored_experiences until linked
        assert given_explore_state.experiences_state[given_experience.uuid].dive_in_phase == DiveInPhase.LINKING_RANKING
        assert given_explore_state.explored_experiences == []


class TestSyncLinkedSkillsToExploreState:
    """Tests for syncing background-linked skills from flow state into the legacy explore state."""

    def test_newly_linked_skills_are_synced_to_explore_state(self):
        # GIVEN an experience projected as LINKING_RANKING before background linking completed
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "PENDING"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        assert given_explore_state.experiences_state[given_experience.uuid].dive_in_phase == DiveInPhase.LINKING_RANKING
        assert given_explore_state.explored_experiences == []

        # AND background linking then populated skills on conversation_flow_state
        given_skill = a_skill("clean vehicles")
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [given_skill]
        given_experience.normalized_title = "Car Washer"

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect dive_in_phase to transition to PROCESSED and both states to have the linked skills
        actual_exp_state = given_explore_state.experiences_state[given_experience.uuid]
        assert actual_exp_state.dive_in_phase == DiveInPhase.PROCESSED
        assert actual_exp_state.experience.top_skills == [given_skill]
        assert actual_exp_state.experience.normalized_experience_title == "Car Washer"
        assert len(given_explore_state.explored_experiences) == 1
        assert [skill for _, skill in given_explore_state.explored_experiences[0].top_skills] == [given_skill]

    def test_newly_linked_experience_with_zero_skills_still_transitions_to_processed(self):
        # GIVEN an experience projected as LINKING_RANKING
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "PENDING"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND background linking finished with zero skills
        given_experience.skill_linking_status = "LINKED"

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect it to transition to PROCESSED and appear in explored_experiences
        assert given_explore_state.experiences_state[given_experience.uuid].dive_in_phase == DiveInPhase.PROCESSED
        assert len(given_explore_state.explored_experiences) == 1

    def test_does_not_overwrite_saved_edits_when_experience_already_has_skills(self):
        # GIVEN a projected experience that already has skills
        given_skill = a_skill("original skill")
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED, skills_linked=True))
        given_flow_state.experiences[0].top_skills = [given_skill]
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        # AND the user edited its title and skills afterwards
        given_edited_title = "Car washer at a busy garage"
        given_explore_state.explored_experiences[0].experience_title = given_edited_title
        given_flow_state.experiences[0].top_skills = [a_skill("other skill")]

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the user's edits and existing skills to remain intact
        assert given_explore_state.explored_experiences[0].experience_title == given_edited_title
        assert [skill for _, skill in given_explore_state.explored_experiences[0].top_skills] == [given_skill]

    def test_does_not_overwrite_user_edits_on_already_processed_zero_skill_experience(self):
        # GIVEN a zero-skill experience that was already synced/projected as PROCESSED
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "LINKED"
        given_experience.remaining_skills = [a_skill("unlinked remaining skill")]
        given_experience.normalized_title = "Car Washer"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND the user edited its remaining_skills and normalized_experience_title (while top_skills stays empty)
        given_explore_state.explored_experiences[0].remaining_skills = []
        given_explore_state.explored_experiences[0].normalized_experience_title = "Custom Car Detailer"

        # WHEN syncing linked skills into explore state again
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the user's edits not to be overwritten even though top_skills is empty
        assert given_explore_state.explored_experiences[0].remaining_skills == []
        assert given_explore_state.explored_experiences[0].normalized_experience_title == "Custom Car Detailer"

    def test_does_not_resurrect_deleted_experience(self):
        # GIVEN an experience projected into explore state and then deleted by the user
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "PENDING"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        given_explore_state.deleted_experiences.append(
            get_editable_experience(given_explore_state.experiences_state[given_experience.uuid].experience)
        )

        # AND background linking then finishes for that deleted experience
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [a_skill("clean vehicles")]

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the deleted experience NOT to be resurrected into explored_experiences
        assert given_explore_state.explored_experiences == []

    def test_newly_linked_skills_are_synced_to_deleted_experience_without_skills(self):
        # GIVEN an experience projected before background linking completed
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_experience = given_flow_state.experiences[0]
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        # AND the user deleted the experience before linking finished
        deleted = given_explore_state.explored_experiences.pop(0)
        given_explore_state.deleted_experiences.append(deleted)
        # AND background linking then populated skills on conversation_flow_state
        given_top_skill = a_skill("clean vehicles")
        given_remaining_skill = a_skill("handle customer complaints")
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [given_top_skill]
        given_experience.remaining_skills = [given_remaining_skill]
        given_experience.normalized_title = "Car Washer"

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the deleted experience to receive the linked skills and normalized title
        actual_deleted = given_explore_state.deleted_experiences[0]
        assert [skill for _, skill in actual_deleted.top_skills] == [given_top_skill]
        assert [skill for _, skill in actual_deleted.remaining_skills] == [given_remaining_skill]
        assert actual_deleted.normalized_experience_title == "Car Washer"

    def test_does_not_overwrite_deleted_experience_that_already_has_user_edited_skills(self):
        # GIVEN an experience projected before background linking completed
        given_flow_state = _given_flow_state(make_experience(WASHING_CARS, WAGED))
        given_experience = given_flow_state.experiences[0]
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)
        # AND the user added their own skill and deleted the experience before linking finished
        given_user_skill = a_skill("user edited skill")
        deleted = given_explore_state.explored_experiences.pop(0)
        deleted.top_skills = [(0, given_user_skill)]
        deleted.normalized_experience_title = "Custom Car Washer"
        given_explore_state.deleted_experiences.append(deleted)
        # AND background linking then populated different skills on conversation_flow_state
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [a_skill("linked skill")]
        given_experience.remaining_skills = [a_skill("linked remaining skill")]
        given_experience.normalized_title = "Car Washer"

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the deleted experience's user edits to remain intact
        actual_deleted = given_explore_state.deleted_experiences[0]
        assert [skill for _, skill in actual_deleted.top_skills] == [given_user_skill]
        assert actual_deleted.remaining_skills == []
        assert actual_deleted.normalized_experience_title == "Custom Car Washer"

    def test_processed_explored_experience_without_top_skills_receives_linked_skills_while_edited_keeps_edits(self):
        # GIVEN two experiences projected while NOT_READY (so both are PROCESSED with empty top_skills)
        given_empty_exp = make_experience(WASHING_CARS, WAGED)
        given_edited_exp = make_experience(SELLING_TOMATOES, SELF)
        given_flow_state = _given_flow_state(given_empty_exp, given_edited_exp)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND the user edited the second experience to have their own top skill and title
        given_user_skill = a_skill("user edited skill")
        given_edited_title = "Running a tomato stall"
        given_explore_state.explored_experiences[1].top_skills = [(0, given_user_skill)]
        given_explore_state.explored_experiences[1].experience_title = given_edited_title

        # AND background linking then populated skills for both in conversation_flow_state
        given_linked_skill = a_skill("clean vehicles")
        given_remaining_skill = a_skill("handle customer complaints")
        given_empty_exp.skill_linking_status = "LINKED"
        given_empty_exp.top_skills = [given_linked_skill]
        given_empty_exp.remaining_skills = [given_remaining_skill]
        given_empty_exp.normalized_title = "Car Washer"

        given_edited_exp.skill_linking_status = "LINKED"
        given_edited_exp.top_skills = [a_skill("other linked skill")]

        # WHEN syncing linked skills into explore state
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the PROCESSED experience with empty top_skills to receive its linked skills
        actual_empty = given_explore_state.explored_experiences[0]
        assert [skill for _, skill in actual_empty.top_skills] == [given_linked_skill]
        assert [skill for _, skill in actual_empty.remaining_skills] == [given_remaining_skill]
        assert actual_empty.normalized_experience_title == "Car Washer"
        assert given_explore_state.experiences_state[given_empty_exp.uuid].experience.top_skills == [given_linked_skill]

        # AND expect the already-edited experience with top_skills to keep its edits
        actual_edited = given_explore_state.explored_experiences[1]
        assert actual_edited.experience_title == given_edited_title
        assert [skill for _, skill in actual_edited.top_skills] == [given_user_skill]

    def test_does_not_overwrite_processed_experience_whose_top_skills_were_cleared_into_remaining_skills(self):
        # GIVEN a LINKED experience projected as PROCESSED with linked top_skills and normalized title
        given_top_skill = a_skill("clean vehicles")
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "LINKED"
        given_experience.top_skills = [given_top_skill]
        given_experience.normalized_title = "Car Washer"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND the user cleared top_skills (moving the skill into remaining_skills) and edited the title
        given_explored = given_explore_state.explored_experiences[0]
        given_explored.remaining_skills = list(given_explored.top_skills)
        given_explored.top_skills = []
        given_explored.normalized_experience_title = "Custom Car Detailer"

        # WHEN syncing linked skills into explore state again
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the cleared top_skills, remaining_skills, and edited title to be preserved
        actual_explored = given_explore_state.explored_experiences[0]
        assert actual_explored.top_skills == []
        assert [skill for _, skill in actual_explored.remaining_skills] == [given_top_skill]
        assert actual_explored.normalized_experience_title == "Custom Car Detailer"

    def test_does_not_overwrite_deleted_zero_top_skills_experience_edits(self):
        # GIVEN a LINKED experience with zero top_skills and one remaining skill, projected as PROCESSED
        given_remaining_skill = a_skill("unlinked remaining skill")
        given_experience = make_experience(WASHING_CARS, WAGED, status="COMPLETE")
        given_experience.skill_linking_status = "LINKED"
        given_experience.remaining_skills = [given_remaining_skill]
        given_experience.normalized_title = "Car Washer"
        given_flow_state = _given_flow_state(given_experience)
        given_explore_state = _given_explore_state()
        project_to_explore_state(given_flow_state, given_explore_state)

        # AND the user cleared remaining_skills, edited normalized_experience_title, and deleted it
        deleted = given_explore_state.explored_experiences.pop(0)
        deleted.remaining_skills = []
        deleted.normalized_experience_title = "Custom Car Detailer"
        given_explore_state.deleted_experiences.append(deleted)

        # WHEN syncing linked skills into explore state again
        sync_linked_skills_to_explore_state(given_flow_state, given_explore_state)

        # THEN expect the deleted experience's edits not to be overwritten
        actual_deleted = given_explore_state.deleted_experiences[0]
        assert actual_deleted.top_skills == []
        assert actual_deleted.remaining_skills == []
        assert actual_deleted.normalized_experience_title == "Custom Car Detailer"
