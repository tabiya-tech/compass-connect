# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for pure ``conversation_flow_state`` diff and background skill-linking update builders."""
from datetime import datetime, timezone

from app.agent.experience.experience_entity import ExperienceEntity
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import (
    DiveInPhase,
    ExperienceState,
    ExploreExperiencesAgentDirectorState,
)
from app.conversation_flows._test_agent_doubles import a_skill
from app.conversation_flows.stages._test_fixtures import make_bundle
from app.conversation_flows.state import (
    ConversationFlowExperience,
    ConversationFlowState,
    next_experience_id,
)
from app.conversation_flows.state_updates import (
    apply_flow_state_bookkeeping,
    claim_skill_linking_update,
    diff_flow_state,
    linked_skills_explore_state_updates,
    linked_skills_update,
    release_skill_linking_update,
)
from app.server_dependencies.database_collections import Collections
from app.store._utils import apply_state_update_to_dict


class TestDiffFlowState:
    """Tests for computing minimal MongoDB updates between two flow states."""

    def test_returns_none_when_nothing_changed(self):
        # GIVEN two identical snapshots of a flow state
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_after = given_before.snapshot()

        # WHEN computing the diff
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect None (no DB write needed)
        assert actual_update is None

    def test_emits_only_changed_fields_and_never_touches_created_at_or_skill_fields(self):
        # GIVEN a flow state with one existing experience
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_exp = ConversationFlowExperience(
            experience_id=next_experience_id(given_before),
            title="Washing cars",
            normalized_title="washing cars",
            experience_type="WAGED",
            responsibilities=["Cleaned seats"],
        )
        given_before.experiences.append(given_exp)
        given_after = given_before.snapshot()
        given_original_updated_at = given_after.updated_at

        # WHEN a turn updates responsibilities, turn_tracking, and marks skill_linking_status PENDING
        given_after.turn_tracking.questions_used += 1
        given_after.experiences[0].responsibilities.append("Vacuumed floors")
        given_after.experiences[0].skill_linking_status = "PENDING"
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        actual_update = diff_flow_state(given_before, given_after, updated_at=given_now)

        # THEN expect a targeted update on CONVERSATION_FLOW_STATE
        assert actual_update is not None
        assert actual_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert not actual_update.unset_fields
        assert actual_update.set_fields["turn_tracking"]["questions_used"] == 1
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.responsibilities"] == [
            "Cleaned seats", "Vacuumed floors"
        ]
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.skill_linking_status"] == "PENDING"
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.linking_input_version"] == 1
        assert actual_update.set_fields["updated_at"] == given_now
        # AND expect diff_flow_state to be pure (not mutating given_after)
        assert given_after.updated_at == given_original_updated_at
        # AND expect untouched fields (created_at, session_id, skill fields, normalized_title) NOT to be emitted
        assert "created_at" not in actual_update.set_fields
        assert "session_id" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.top_skills" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.remaining_skills" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.normalized_title" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.linking_started_at" not in actual_update.set_fields

    def test_bumps_linking_input_version_and_clears_lease_when_pending_inputs_change(self):
        # GIVEN a PENDING experience with an active lease at input version 2
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_started_at = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_exp = ConversationFlowExperience(
            experience_id=next_experience_id(given_before),
            title="Washing cars",
            experience_type="WAGED",
            skill_linking_status="PENDING",
            linking_started_at=given_started_at,
            linking_input_version=2,
            linking_attempts=3,
        )
        given_before.experiences.append(given_exp)
        given_after = given_before.snapshot()

        # WHEN a turn edits the title (a skill-linking input field)
        given_after.experiences[0].title = "Washing trucks"
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect linking_input_version to increment and the active lease to be cleared
        assert actual_update is not None
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.linking_input_version"] == 3
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.linking_started_at"] is None
        # AND expect the new inputs to get all their linking attempts
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.linking_attempts"] == 0
        # AND expect skill_linking_status not to be overwritten
        assert f"experiences.{given_exp.uuid}.skill_linking_status" not in actual_update.set_fields
        # AND expect diff_flow_state itself not to mutate given_after
        assert given_after.experiences[0].linking_attempts == 3
        assert given_after.experiences[0].linking_started_at == given_started_at
        assert given_after.experiences[0].linking_input_version == 2

        # WHEN apply_flow_state_bookkeeping mirrors the persisted diff onto given_after
        apply_flow_state_bookkeeping(given_after, actual_update)

        # THEN expect the in-memory state to reflect the reset attempts, cleared lease, and bumped versions
        assert given_after.turn_revision == 1
        assert given_after.experiences[0].linking_input_version == 3
        assert given_after.experiences[0].linking_started_at is None
        assert given_after.experiences[0].linking_attempts == 0

    def test_does_not_bump_linking_input_version_when_only_non_input_fields_change(self):
        # GIVEN a PENDING experience with an active lease
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_started_at = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_exp = ConversationFlowExperience(
            experience_id=next_experience_id(given_before),
            title="Washing cars",
            experience_type="WAGED",
            skill_linking_status="PENDING",
            linking_started_at=given_started_at,
            linking_input_version=1,
        )
        given_before.experiences.append(given_exp)
        given_after = given_before.snapshot()

        # WHEN a turn updates only non-input metadata fields
        given_after.experiences[0].depth_questions_asked += 1
        given_after.experiences[0].status = "COMPLETE"
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect neither linking_input_version nor linking_started_at to be emitted
        assert actual_update is not None
        assert f"experiences.{given_exp.uuid}.linking_input_version" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.linking_started_at" not in actual_update.set_fields

    def test_requires_the_revision_it_started_from_and_increments_it(self):
        # GIVEN a flow state that was saved by three turns
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_before.turn_revision = 3
        given_after = given_before.snapshot()
        given_after.turn_tracking.questions_used += 1

        # WHEN computing the diff
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect the update to apply only to the revision the turn started from
        assert actual_update is not None
        assert actual_update.filter_conditions == {"turn_revision": {"$in": [3]}}
        assert actual_update.require_match is True
        # AND expect it to increment the revision
        assert actual_update.set_fields["turn_revision"] == 4

    def test_the_first_revision_also_matches_a_document_without_one(self):
        # GIVEN a flow state that was never saved by a turn that knows about revisions
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_after = given_before.snapshot()
        given_after.turn_tracking.questions_used += 1

        # WHEN computing the diff
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect a missing revision to match too
        assert actual_update is not None
        assert actual_update.filter_conditions == {"turn_revision": {"$in": [0, None]}}

    def test_emits_set_for_added_experience_and_unset_for_merged_experience(self):
        # GIVEN a flow state with one existing experience
        given_before = ConversationFlowState.new(session_id=1, bundle=make_bundle())
        given_removed = ConversationFlowExperience(
            experience_id=next_experience_id(given_before),
            title="Old job",
            experience_type="WAGED",
        )
        given_before.experiences.append(given_removed)
        given_after = given_before.snapshot()

        # WHEN the old experience is removed (merged away) and a new experience is added
        given_after.experiences.clear()
        given_added = ConversationFlowExperience(
            experience_id=next_experience_id(given_after),
            title="New job",
            experience_type="WAGED",
        )
        given_after.experiences.append(given_added)
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect $set for the added experience and $unset for the removed one
        assert actual_update is not None
        assert actual_update.set_fields[f"experiences.{given_added.uuid}"]["title"] == "New job"
        assert actual_update.unset_fields == [f"experiences.{given_removed.uuid}"]


class TestLinkedSkillsUpdate:
    """Tests for building atomic background skill-linking updates."""

    def test_builds_guarded_update_with_skills_and_updated_at(self):
        # GIVEN skills found for an experience
        given_now = datetime(2026, 12, 24, 12, 5, tzinfo=timezone.utc)
        given_top = [a_skill("wash vehicles")]
        given_remaining = [a_skill("wax surfaces")]

        # WHEN building the linked skills update
        actual_update = linked_skills_update(
            "exp-uuid-1",
            top_skills=given_top,
            remaining_skills=given_remaining,
            normalized_title="Car Washer",
            updated_at=given_now,
        )

        # THEN expect a guarded $set on the experience's skill fields and updated_at only
        assert actual_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert actual_update.filter_conditions == {
            "experiences.exp-uuid-1": {"$exists": True},
            "experiences.exp-uuid-1.skill_linking_status": {"$ne": "LINKED"},
        }
        assert not actual_update.unset_fields
        assert actual_update.set_fields["experiences.exp-uuid-1.skill_linking_status"] == "LINKED"
        assert actual_update.set_fields["experiences.exp-uuid-1.linking_started_at"] is None
        assert actual_update.set_fields["experiences.exp-uuid-1.normalized_title"] == "Car Washer"
        assert len(actual_update.set_fields["experiences.exp-uuid-1.top_skills"]) == 1
        assert len(actual_update.set_fields["experiences.exp-uuid-1.remaining_skills"]) == 1
        assert actual_update.set_fields["updated_at"] == given_now
        # AND expect the turn revision to be left alone, so linking never conflicts with a turn
        assert "turn_revision" not in actual_update.set_fields
        assert actual_update.require_match is False

    def test_omits_normalized_title_when_none(self):
        # GIVEN no normalized title from the linker
        # WHEN building the linked skills update
        actual_update = linked_skills_update(
            "exp-uuid-2",
            top_skills=[],
            remaining_skills=[],
            normalized_title=None,
        )

        # THEN expect normalized_title not to be overwritten and linking_started_at to be cleared
        assert "experiences.exp-uuid-2.normalized_title" not in actual_update.set_fields
        assert actual_update.set_fields["experiences.exp-uuid-2.linking_started_at"] is None

    def test_fences_commit_by_started_at_and_input_version_when_provided(self):
        # GIVEN a worker lease timestamp and input version
        given_started_at = datetime(2026, 12, 24, 12, 5, tzinfo=timezone.utc)

        # WHEN building linked_skills_update with version 0 and with version 2
        actual_v0 = linked_skills_update(
            "exp-uuid-1",
            top_skills=[],
            remaining_skills=[],
            normalized_title=None,
            started_at=given_started_at,
            expected_input_version=0,
        )
        actual_v2 = linked_skills_update(
            "exp-uuid-1",
            top_skills=[],
            remaining_skills=[],
            normalized_title=None,
            started_at=given_started_at,
            expected_input_version=2,
        )

        # THEN expect both started_at and input version guards in filter_conditions
        assert actual_v0.filter_conditions["experiences.exp-uuid-1.linking_started_at"] == {"$eq": given_started_at}
        assert actual_v0.filter_conditions["experiences.exp-uuid-1.linking_input_version"] == {"$in": [0, None]}
        assert actual_v2.filter_conditions["experiences.exp-uuid-1.linking_started_at"] == {"$eq": given_started_at}
        assert actual_v2.filter_conditions["experiences.exp-uuid-1.linking_input_version"] == {"$in": [2]}


class TestSkillLinkingLeaseUpdates:
    """Tests for claiming and releasing the in-flight background skill-linking lease."""

    def test_claim_builds_guarded_update_for_missing_null_or_stale_lease(self):
        # GIVEN a claim timestamp and a staleness cutoff
        given_started_at = datetime(2026, 12, 24, 12, 5, tzinfo=timezone.utc)
        given_stale_before = datetime(2026, 12, 24, 12, 3, tzinfo=timezone.utc)

        # WHEN building the claim update
        actual_update = claim_skill_linking_update(
            "exp-uuid-1",
            started_at=given_started_at,
            stale_before=given_stale_before,
        )

        # THEN expect a guarded $set on linking_started_at, linking_attempts and updated_at
        assert actual_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert actual_update.set_fields == {
            "experiences.exp-uuid-1.linking_started_at": given_started_at,
            "experiences.exp-uuid-1.linking_attempts": 1,
            "updated_at": given_started_at,
        }
        assert actual_update.filter_conditions == {
            "experiences.exp-uuid-1": {"$exists": True},
            "experiences.exp-uuid-1.skill_linking_status": {"$ne": "LINKED"},
            "$or": [
                {"experiences.exp-uuid-1.linking_started_at": {"$exists": False}},
                {"experiences.exp-uuid-1.linking_started_at": {"$eq": None}},
                {"experiences.exp-uuid-1.linking_started_at": {"$lt": given_stale_before}},
            ],
            "experiences.exp-uuid-1.linking_attempts": {"$in": [0, None]},
        }

    def test_claim_includes_input_version_filter_when_provided(self):
        # GIVEN a claim timestamp and staleness cutoff
        given_started_at = datetime(2026, 12, 24, 12, 5, tzinfo=timezone.utc)
        given_stale_before = datetime(2026, 12, 24, 12, 3, tzinfo=timezone.utc)

        # WHEN building claims with expected_input_version 0 and 2
        actual_v0 = claim_skill_linking_update(
            "exp-uuid-1",
            started_at=given_started_at,
            stale_before=given_stale_before,
            expected_input_version=0,
        )
        actual_v2 = claim_skill_linking_update(
            "exp-uuid-1",
            started_at=given_started_at,
            stale_before=given_stale_before,
            expected_input_version=2,
        )

        # THEN expect 0 to also match legacy missing/None documents and 2 to match only 2
        assert actual_v0.filter_conditions["experiences.exp-uuid-1.linking_input_version"] == {"$in": [0, None]}
        assert actual_v2.filter_conditions["experiences.exp-uuid-1.linking_input_version"] == {"$in": [2]}

    def test_release_clears_lease_only_when_started_at_matches(self):
        # GIVEN the timestamp of a claimed lease
        given_started_at = datetime(2026, 12, 24, 12, 5, tzinfo=timezone.utc)
        given_now = datetime(2026, 12, 24, 12, 6, tzinfo=timezone.utc)

        # WHEN building the release update
        actual_update = release_skill_linking_update(
            "exp-uuid-1",
            started_at=given_started_at,
            updated_at=given_now,
        )

        # THEN expect a guarded $set clearing linking_started_at only for that claim
        assert actual_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert actual_update.set_fields == {
            "experiences.exp-uuid-1.linking_started_at": None,
            "updated_at": given_now,
        }
        assert actual_update.filter_conditions == {
            "experiences.exp-uuid-1": {"$exists": True},
            "experiences.exp-uuid-1.linking_started_at": {"$eq": given_started_at},
        }


class TestLinkedSkillsExploreStateUpdates:
    """Tests for persisting background-linked skills into explore_experiences_director_state."""

    def test_updates_experience_state_and_pushes_editable_experience(self):
        # GIVEN an explore state with one LINKING_RANKING experience and no explored experiences yet
        given_entity = ExperienceEntity(
            uuid="exp-uuid-1",
            experience_title="Washing cars",
            normalized_experience_title="Car Washer",
            top_skills=[a_skill("wash vehicles")],
            remaining_skills=[a_skill("wax surfaces")],
        )
        given_explore_state = ExploreExperiencesAgentDirectorState(
            session_id=1,
            experiences_state={
                given_entity.uuid: ExperienceState(
                    dive_in_phase=DiveInPhase.LINKING_RANKING,
                    experience=given_entity.model_copy(update={"top_skills": [], "remaining_skills": []}),
                )
            },
            explored_experiences=[],
        )
        given_doc = given_explore_state.model_dump()

        # WHEN applying the updates
        actual_updates = linked_skills_explore_state_updates(
            given_entity, editable=get_editable_experience(given_entity))
        assert [u.collection for u in actual_updates] == [
            Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
            Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE,
        ]
        assert [apply_state_update_to_dict(given_doc, u) for u in actual_updates] == [True, True]

        # THEN experiences_state is PROCESSED with skills and explored_experiences holds the editable copy
        actual_reloaded = ExploreExperiencesAgentDirectorState.from_document(given_doc)
        actual_exp_state = actual_reloaded.experiences_state[given_entity.uuid]
        assert actual_exp_state.dive_in_phase == DiveInPhase.PROCESSED
        assert actual_exp_state.experience.normalized_experience_title == "Car Washer"
        assert [s.preferredLabel for s in actual_exp_state.experience.top_skills] == ["wash vehicles"]
        assert [s.preferredLabel for s in actual_exp_state.experience.remaining_skills] == ["wax surfaces"]
        assert len(actual_reloaded.explored_experiences) == 1
        assert [s.preferredLabel for _, s in actual_reloaded.explored_experiences[0].top_skills] == ["wash vehicles"]

    def test_skips_push_when_already_explored_deleted_or_explored_is_none(self):
        # GIVEN an entity whose skills just finished linking
        given_entity = ExperienceEntity(
            uuid="exp-uuid-1",
            experience_title="Washing cars",
            top_skills=[a_skill("wash vehicles")],
        )
        given_push_update = linked_skills_explore_state_updates(
            given_entity, editable=get_editable_experience(given_entity))[1]

        # CASE 1: already present in explored_experiences
        doc_already_explored = ExploreExperiencesAgentDirectorState(
            session_id=1,
            experiences_state={
                given_entity.uuid: ExperienceState(dive_in_phase=DiveInPhase.LINKING_RANKING, experience=given_entity)
            },
            explored_experiences=[get_editable_experience(given_entity)],
        ).model_dump()
        assert apply_state_update_to_dict(doc_already_explored, given_push_update) is False

        # CASE 2: present in deleted_experiences
        doc_deleted = ExploreExperiencesAgentDirectorState(
            session_id=1,
            experiences_state={
                given_entity.uuid: ExperienceState(dive_in_phase=DiveInPhase.LINKING_RANKING, experience=given_entity)
            },
            explored_experiences=[],
            deleted_experiences=[get_editable_experience(given_entity)],
        ).model_dump()
        assert apply_state_update_to_dict(doc_deleted, given_push_update) is False

        # CASE 3: explored_experiences is None (legacy un-upgraded document)
        doc_none = ExploreExperiencesAgentDirectorState(
            session_id=1,
            experiences_state={
                given_entity.uuid: ExperienceState(dive_in_phase=DiveInPhase.LINKING_RANKING, experience=given_entity)
            },
            explored_experiences=None,
        ).model_dump()
        assert apply_state_update_to_dict(doc_none, given_push_update) is False
