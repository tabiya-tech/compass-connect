# pylint: disable=missing-function-docstring  # test names describe each test
from datetime import datetime, timezone

import pytest

from app.conversation_flows.config.loader import FlowBundle, clear_spec_cache, load_flow_bundle
from app.conversation_flows.state import (
    ConversationFlowExperience,
    ConversationFlowState,
    next_experience_id,
)
from app.conversation_flows.state_updates import diff_flow_state, linked_skills_update
from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    clear_spec_cache()
    return load_flow_bundle("compass_lite", "kenya_en")


def _given_skill(label: str = "wash cars") -> SkillEntity:
    return SkillEntity(
        id=f"id_{label}",
        UUID=f"uuid_{label}",
        preferredLabel=label,
        altLabels=[],
        description=label,
        score=0.9,
        skillType="skill/competence",
    )


class TestDiffFlowState:
    """Tests for computing minimal MongoDB updates between two flow states."""

    def test_returns_none_when_nothing_changed(self, given_bundle: FlowBundle):
        # GIVEN two identical snapshots of a flow state
        given_before = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_after = given_before.snapshot()

        # WHEN computing the diff
        actual_update = diff_flow_state(given_before, given_after)

        # THEN expect None (no DB write needed)
        assert actual_update is None

    def test_emits_only_changed_fields_and_never_touches_created_at_or_skill_fields(self, given_bundle: FlowBundle):
        # GIVEN a flow state with one existing experience
        given_before = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_exp = ConversationFlowExperience(
            experience_id=next_experience_id(given_before),
            title="Washing cars",
            normalized_title="washing cars",
            experience_type="WAGED",
            responsibilities=["Cleaned seats"],
        )
        given_before.experiences.append(given_exp)
        given_after = given_before.snapshot()

        # WHEN a turn updates responsibilities, turn_tracking, and marks ready_for_skill_linking
        given_after.turn_tracking.questions_used += 1
        given_after.experiences[0].responsibilities.append("Vacuumed floors")
        given_after.experiences[0].ready_for_skill_linking = True
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        actual_update = diff_flow_state(given_before, given_after, updated_at=given_now)

        # THEN expect a targeted update on CONVERSATION_FLOW_STATE
        assert actual_update is not None
        assert actual_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert actual_update.unset_fields == []
        assert actual_update.set_fields["turn_tracking"]["questions_used"] == 1
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.responsibilities"] == [
            "Cleaned seats", "Vacuumed floors"
        ]
        assert actual_update.set_fields[f"experiences.{given_exp.uuid}.ready_for_skill_linking"] is True
        assert actual_update.set_fields["updated_at"] == given_now
        assert given_after.updated_at == given_now
        # AND expect untouched fields (created_at, session_id, skill fields, normalized_title) NOT to be emitted
        assert "created_at" not in actual_update.set_fields
        assert "session_id" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.top_skills" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.remaining_skills" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.skills_linked" not in actual_update.set_fields
        assert f"experiences.{given_exp.uuid}.normalized_title" not in actual_update.set_fields

    def test_emits_set_for_added_experience_and_unset_for_merged_experience(self, given_bundle: FlowBundle):
        # GIVEN a flow state with one existing experience
        given_before = ConversationFlowState.new(session_id=1, bundle=given_bundle)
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
        given_top = [_given_skill("wash vehicles")]
        given_remaining = [_given_skill("wax surfaces")]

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
        assert actual_update.filter_conditions == {"experiences.exp-uuid-1": {"$exists": True}}
        assert actual_update.unset_fields == []
        assert actual_update.set_fields["experiences.exp-uuid-1.skills_linked"] is True
        assert actual_update.set_fields["experiences.exp-uuid-1.normalized_title"] == "Car Washer"
        assert len(actual_update.set_fields["experiences.exp-uuid-1.top_skills"]) == 1
        assert len(actual_update.set_fields["experiences.exp-uuid-1.remaining_skills"]) == 1
        assert actual_update.set_fields["updated_at"] == given_now
        assert "experiences.exp-uuid-1.ready_for_skill_linking" not in actual_update.set_fields

    def test_omits_normalized_title_when_none(self):
        # GIVEN no normalized title from the linker
        actual_update = linked_skills_update(
            "exp-uuid-2",
            top_skills=[],
            remaining_skills=[],
            normalized_title=None,
        )

        # THEN expect normalized_title not to be overwritten
        assert "experiences.exp-uuid-2.normalized_title" not in actual_update.set_fields
