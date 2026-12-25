# pylint: disable=missing-function-docstring  # test names describe each test
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from app.agent.agent_types import LLMStats
from app.conversation_flows.config.loader import FlowBundle, clear_spec_cache, load_flow_bundle
from app.conversation_flows.state import (
    LINKER_TIMEOUT_SECONDS,
    LINKING_LEASE_SECONDS,
    MAX_LINKING_ATTEMPTS,
    AddExperienceCall,
    AddResponsibilitiesCall,
    CurrentTarget,
    ExtractionResult,
    GuardrailResult,
    ConversationFlowExperience,
    ConversationFlowState,
    TurnTrace,
    MarkTopicCoveredCall,
    NextDirective,
    RecordResult,
    ToolCall,
    ToolResult,
    TurnDiff,
    UpdateExperienceCall,
    next_experience_id,
)
from app.vector_search.esco_entities import SkillEntity

_TOOL_CALL_ADAPTER = TypeAdapter(ToolCall)


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    clear_spec_cache()
    return load_flow_bundle("compass_lite", "kenya_en")


def _given_skill() -> SkillEntity:
    return SkillEntity(
        id="skill_id",
        UUID="skill_uuid",
        preferredLabel="sell goods",
        altLabels=["selling"],
        description="sell goods to customers",
        score=0.9,
        skillType="skill/competence",
    )


def _given_full_state(bundle: FlowBundle) -> ConversationFlowState:
    """A state with every nested model filled in, to exercise serialization."""
    state = ConversationFlowState.new(session_id=42, bundle=bundle)
    state.turn_tracking.questions_used = 3
    state.turn_tracking.phase = "depth"
    state.turn_tracking.current_target = CurrentTarget(kind="experience", id="exp_0", is_rephrase=True)
    state.turn_tracking.previous_questions = ["What work have you done?"]
    state.turn_tracking.last_assistant_message = "What work have you done?"
    state.topic_coverage["own_account"].status = "COVERED"
    state.topic_coverage["own_account"].reason = "experience_added"
    state.experiences.append(ConversationFlowExperience(
        experience_id=next_experience_id(state),
        title="Selling tomatoes",
        experience_type="SELF_EMPLOYMENT",
        responsibilities=["I sell tomatoes at the market"],
        questions_and_answers=[("What work have you done?", "I sell tomatoes")],
        reported_under_topic_id="own_account",
        status="COMPLETE",
        depth_ended_by="questions_per_experience",
        skill_linking_status="LINKED",
        top_skills=[_given_skill()],
        remaining_skills=[_given_skill()],
    ))
    state.finished = True
    state.finish_reason = "all_goals_met"
    return state


class TestConversationFlowStateNew:
    """Tests for creating the state of a new session from a flow bundle."""

    def test_creates_one_not_covered_entry_per_topic(self, given_bundle: FlowBundle):
        # GIVEN the lite flow bundle
        # WHEN a new session state is created
        actual_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)

        # THEN expect one coverage entry per topic, in flow order
        assert list(actual_state.topic_coverage) == list(given_bundle.flow.config.topic_ids)
        # AND expect every topic to start not covered and unasked
        for actual_coverage in actual_state.topic_coverage.values():
            assert actual_coverage.status == "NOT_COVERED"
            assert actual_coverage.attempts == 0

    def test_pins_the_specs_it_started_with(self, given_bundle: FlowBundle):
        # GIVEN the lite flow bundle
        # WHEN a new session state is created
        actual_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)

        # THEN expect the ids, version and hashes of every spec to be pinned
        assert actual_state.pinned.flow_id == given_bundle.flow.config.id
        assert actual_state.pinned.flow_version == given_bundle.flow.config.version
        assert actual_state.pinned.flow_hash == given_bundle.flow.hash
        assert actual_state.pinned.experience_types_id == given_bundle.experience_types.config.id
        assert actual_state.pinned.experience_types_hash == given_bundle.experience_types.hash
        assert actual_state.pinned.region_context_id == given_bundle.region_context.config.id
        assert actual_state.pinned.region_context_hash == given_bundle.region_context.hash

    def test_starts_at_the_opener_with_the_full_budget(self, given_bundle: FlowBundle):
        # GIVEN the lite flow bundle
        # WHEN a new session state is created
        actual_state = ConversationFlowState.new(session_id=7, bundle=given_bundle)

        # THEN expect the session to be at the opener, with the flow's whole budget left
        assert actual_state.session_id == 7
        assert actual_state.turn_tracking.phase == "opener"
        assert actual_state.turn_tracking.max_questions == given_bundle.flow.config.strategy.max_questions
        assert actual_state.turn_tracking.questions_remaining == given_bundle.flow.config.strategy.max_questions
        # AND expect no experiences and an unfinished session
        assert not actual_state.experiences
        assert actual_state.finished is False
        assert actual_state.finish_reason is None


class TestAlignTopicCoverage:
    """Tests for bringing the topic coverage in line with a spec that changed under a running session."""

    def test_a_topic_added_to_the_spec_starts_not_covered_and_the_rest_keep_their_coverage(
            self, given_bundle: FlowBundle):
        # GIVEN a session that covered its first topic, saved before its last topic was added to the spec
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_first_topic, *_, given_new_topic = given_bundle.flow.config.topic_ids
        given_state.topic_coverage[given_first_topic].status = "COVERED"
        del given_state.topic_coverage[given_new_topic]

        # WHEN the coverage is aligned with the spec
        given_state.align_topic_coverage(given_bundle.flow.config)

        # THEN expect one entry per topic of the spec, in flow order
        assert list(given_state.topic_coverage) == list(given_bundle.flow.config.topic_ids)
        # AND expect the new topic to start not covered
        assert given_state.topic_coverage[given_new_topic].status == "NOT_COVERED"
        # AND expect the coverage already recorded to be kept
        assert given_state.topic_coverage[given_first_topic].status == "COVERED"

    def test_a_topic_removed_from_the_spec_is_dropped(self, given_bundle: FlowBundle):
        # GIVEN a session that still has coverage for a topic the spec no longer has
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_state.topic_coverage["a_removed_topic"] = given_state.topic_coverage[
            given_bundle.flow.config.topic_ids[0]].model_copy()

        # WHEN the coverage is aligned with the spec
        given_state.align_topic_coverage(given_bundle.flow.config)

        # THEN expect the removed topic to be gone
        assert "a_removed_topic" not in given_state.topic_coverage
        assert list(given_state.topic_coverage) == list(given_bundle.flow.config.topic_ids)


class TestConversationFlowStateSerialization:
    """Tests that the session state survives being stored and read back."""

    def test_round_trips_through_model_dump_and_model_validate(self, given_bundle: FlowBundle):
        # GIVEN a state with every nested model filled in
        given_state = _given_full_state(given_bundle)

        # WHEN it is dumped (as it would be stored in Mongo) and read back
        actual_state = ConversationFlowState.model_validate(given_state.model_dump())

        # THEN expect the same state
        assert actual_state == given_state
        # AND expect the experience to keep its uuid and skills
        assert actual_state.experiences[0].uuid == given_state.experiences[0].uuid
        assert actual_state.experiences[0].top_skills[0].preferredLabel == "sell goods"

    def test_round_trips_through_json(self, given_bundle: FlowBundle):
        # GIVEN a state with every nested model filled in
        given_state = _given_full_state(given_bundle)

        # WHEN it is dumped to JSON and read back
        actual_state = ConversationFlowState.model_validate_json(given_state.model_dump_json())

        # THEN expect the same state, with Q&A pairs back as tuples
        assert actual_state == given_state
        assert actual_state.experiences[0].questions_and_answers == [("What work have you done?", "I sell tomatoes")]

    def test_unknown_key_is_rejected(self, given_bundle: FlowBundle):
        # GIVEN a dumped state with a key the model does not know
        given_data = ConversationFlowState.new(session_id=1, bundle=given_bundle).model_dump()
        given_data["turn_tracking"]["unexpected_key"] = 1

        # WHEN it is read back
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="unexpected_key"):
            ConversationFlowState.model_validate(given_data)


class TestSnapshot:
    """Tests for the snapshot taken before Stage 3."""

    def test_snapshot_does_not_change_when_the_state_changes(self, given_bundle: FlowBundle):
        # GIVEN a state with one experience
        given_state = _given_full_state(given_bundle)

        # WHEN a snapshot is taken
        actual_snapshot = given_state.snapshot()
        # AND the state is changed afterwards
        given_state.experiences[0].responsibilities.append("I count the money")
        given_state.topic_coverage["unpaid"].status = "COVERED"
        given_state.turn_tracking.previous_questions.append("Another question?")

        # THEN expect the snapshot to keep the values from before the change
        assert actual_snapshot.experiences[0].responsibilities == ["I sell tomatoes at the market"]
        assert actual_snapshot.topic_coverage["unpaid"].status == "NOT_COVERED"
        assert actual_snapshot.turn_tracking.previous_questions == ["What work have you done?"]


class TestExperienceIds:
    """Tests for experience ids, uuids and lookups."""

    def test_ids_follow_creation_order(self, given_bundle: FlowBundle):
        # GIVEN a new state
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)

        # WHEN three experience ids are handed out
        actual_ids = [next_experience_id(given_state) for _ in range(3)]

        # THEN expect exp_0, exp_1 and exp_2
        assert actual_ids == ["exp_0", "exp_1", "exp_2"]

    def test_ids_are_not_reused_after_an_experience_is_removed(self, given_bundle: FlowBundle):
        # GIVEN a state with two experiences
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        for given_title in ("first", "second"):
            given_state.experiences.append(ConversationFlowExperience(
                experience_id=next_experience_id(given_state), title=given_title, experience_type="UNKNOWN"))
        # AND the last one was merged away
        given_state.experiences.pop()

        # WHEN the next experience id is handed out
        actual_id = next_experience_id(given_state)

        # THEN expect a new id, not the removed one
        assert actual_id == "exp_2"

    def test_find_experience_returns_the_matching_experience_or_none(self, given_bundle: FlowBundle):
        # GIVEN a state with one experience
        given_state = _given_full_state(given_bundle)

        # WHEN experiences are looked up by id
        actual_found = given_state.find_experience("exp_0")
        actual_missing = given_state.find_experience("exp_99")

        # THEN expect the existing one to be found, and the made-up one not to be
        assert actual_found is given_state.experiences[0]
        assert actual_missing is None

    def test_each_experience_gets_its_own_uuid(self):
        # GIVEN two experiences created without a uuid
        # WHEN they are created
        actual_first = ConversationFlowExperience(experience_id="exp_0", title="a", experience_type="UNKNOWN")
        actual_second = ConversationFlowExperience(experience_id="exp_1", title="b", experience_type="UNKNOWN")

        # THEN expect each to get a different uuid
        assert actual_first.uuid
        assert actual_first.uuid != actual_second.uuid


class TestQuestionsRemaining:
    """Tests for the remaining question budget."""

    @pytest.mark.parametrize("given_used, expected_remaining", [(0, 5), (3, 2), (5, 0), (7, 0)])
    def test_is_the_budget_left_and_never_negative(self, given_bundle: FlowBundle, given_used: int, expected_remaining: int):
        # GIVEN a state with a budget of 5 questions, of which some were used
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_state.turn_tracking.max_questions = 5
        given_state.turn_tracking.questions_used = given_used

        # WHEN the remaining questions are read
        actual_remaining = given_state.turn_tracking.questions_remaining

        # THEN expect the budget left, never below zero
        assert actual_remaining == expected_remaining


class TestToolCallDiscriminator:
    """Tests that Extractor tool calls parse into the right model."""

    @pytest.mark.parametrize("given_data, expected_type", [
        ({"tool": "add_experience", "title": "Selling tomatoes", "experience_type": "SELF_EMPLOYMENT",
          "responsibilities": ["I sell tomatoes"]}, AddExperienceCall),
        ({"tool": "update_experience", "experience_id": "exp_0", "experience_type": "UNSEEN_UNPAID"}, UpdateExperienceCall),
        ({"tool": "add_responsibilities", "experience_id": "exp_0", "responsibilities": ["I count the money"]}, AddResponsibilitiesCall),
        ({"tool": "mark_topic_covered", "topic": "unpaid", "reason": "none_reported"}, MarkTopicCoveredCall),
    ], ids=["add_experience", "update_experience", "add_responsibilities", "mark_topic_covered"])
    def test_parses_each_tool_into_its_own_model(self, given_data: dict, expected_type: type):
        # GIVEN a tool call as the Extractor would emit it
        # WHEN it is parsed as a ToolCall
        actual_call = _TOOL_CALL_ADAPTER.validate_python(given_data)

        # THEN expect the model for that tool
        assert isinstance(actual_call, expected_type)
        assert actual_call.tool == given_data["tool"]

    @pytest.mark.parametrize("given_data", [
        {"tool": "delete_everything"},
        {"title": "Selling tomatoes", "experience_type": "SELF_EMPLOYMENT"},
    ], ids=["unknown_tool", "missing_tool"])
    def test_rejects_an_unknown_or_missing_tool(self, given_data: dict):
        # GIVEN a tool call with an unknown tool or no tool at all
        # WHEN it is parsed as a ToolCall
        # THEN expect a validation error
        with pytest.raises(ValidationError):
            _TOOL_CALL_ADAPTER.validate_python(given_data)

    def test_rejects_a_partial_topic_reason(self):
        # GIVEN a mark_topic_covered call with a reason the Extractor may not use
        given_data = {"tool": "mark_topic_covered", "topic": "unpaid", "reason": "partial"}

        # WHEN it is parsed as a ToolCall
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="reason"):
            _TOOL_CALL_ADAPTER.validate_python(given_data)

    def test_extraction_result_parses_mixed_tool_calls_in_order(self):
        # GIVEN an Extractor result with several kinds of tool calls
        given_data = {
            "reasoning": "The person sells tomatoes and has no unpaid work.",
            "intent": "PROVIDED_TARGET_INFO",
            "tool_calls": [
                {"tool": "add_experience", "title": "Selling tomatoes", "experience_type": "SELF_EMPLOYMENT"},
                {"tool": "mark_topic_covered", "topic": "unpaid", "reason": "none_reported", "note": "said none"},
            ],
        }

        # WHEN it is parsed
        actual_result = ExtractionResult.model_validate(given_data)

        # THEN expect each call to keep its order and model
        assert [type(call) for call in actual_result.tool_calls] == [AddExperienceCall, MarkTopicCoveredCall]
        # AND expect it not to be an error turn
        assert actual_result.is_error_turn is False

    def test_extraction_result_rejects_an_unknown_intent(self):
        # GIVEN an Extractor result with an intent the harness does not know
        given_data = {"reasoning": "", "intent": "SMALL_TALK", "tool_calls": []}

        # WHEN it is parsed
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="intent"):
            ExtractionResult.model_validate(given_data)


class TestTurnTrace:
    """Tests for the per-turn trace."""

    def test_round_trips_a_full_turn(self):
        # GIVEN a trace with the output of every stage
        given_trace = TurnTrace(
            extraction=ExtractionResult(reasoning="r", intent="PROVIDED_TARGET_INFO", tool_calls=[
                AddExperienceCall(title="Selling tomatoes", experience_type="SELF_EMPLOYMENT")]),
            record=RecordResult(tool_results=[ToolResult(ok=True, tool="add_experience", experience_id="exp_0")]),
            diff=TurnDiff(experiences_added=["exp_0"], tasks_added_by_exp={"exp_0": ["I sell tomatoes"]}),
            directive=NextDirective(action="ASK_DEPTH", ask_mode="adapted", phase="depth", reason="depth_sticky",
                                    target=CurrentTarget(kind="experience", id="exp_0"), target_experience_id="exp_0"),
            guardrail=GuardrailResult(message="What did you do first?", action="ASK_DEPTH"),
            llm_calls=[LLMStats(prompt_token_count=10, response_token_count=5, response_time_in_sec=0.5)],
        )

        # WHEN it is dumped and read back
        actual_trace = TurnTrace.model_validate(given_trace.model_dump())

        # THEN expect the same trace
        assert actual_trace == given_trace

    def test_turn_zero_has_no_extraction(self):
        # GIVEN the opener turn, which skips the Extractor and the record stage
        # WHEN its trace is created with only a directive
        actual_trace = TurnTrace(
            directive=NextDirective(action="ASK_TOPIC", ask_mode="fixed", phase="opener", reason="opener", base_text="Hello."))

        # THEN expect the skipped stages to be empty
        assert actual_trace.extraction is None
        assert actual_trace.record is None
        assert actual_trace.diff is None
        assert not actual_trace.llm_calls


class TestConversationFlowStateTimestampsAndDocument:
    """Tests for timestamps, pending skills, and MongoDB document serialization."""

    def test_new_sets_utc_created_at_and_updated_at(self, given_bundle: FlowBundle):
        # GIVEN the lite flow bundle
        # WHEN a new session state is created
        actual_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)

        # THEN expect both timestamps to be set in UTC and equal
        assert actual_state.created_at is not None
        assert actual_state.updated_at is not None
        assert actual_state.created_at == actual_state.updated_at
        assert actual_state.created_at.tzinfo is not None

    def test_pending_skill_experience_ids_reflects_ready_and_unlinked(self, given_bundle: FlowBundle):
        # GIVEN a state with three experiences in different linking states
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_state.experiences.extend([
            ConversationFlowExperience(experience_id="exp_0", title="A", experience_type="WAGED",
                                       skill_linking_status="PENDING"),
            ConversationFlowExperience(experience_id="exp_1", title="B", experience_type="WAGED",
                                       skill_linking_status="LINKED"),
            ConversationFlowExperience(experience_id="exp_2", title="C", experience_type="WAGED",
                                       skill_linking_status="NOT_READY"),
        ])

        # WHEN reading pending_skill_experience_ids
        # THEN expect only the ready-and-unlinked experience
        assert given_state.pending_skill_experience_ids == ["exp_0"]

    def test_exhausted_experiences_are_failed_and_not_pending(self, given_bundle: FlowBundle):
        # GIVEN a pending experience that used up its attempts, and one whose last attempt is still running
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_state.experiences.extend([
            ConversationFlowExperience(experience_id="exp_0", title="A", experience_type="WAGED",
                                       skill_linking_status="PENDING", linking_attempts=MAX_LINKING_ATTEMPTS),
            ConversationFlowExperience(experience_id="exp_1", title="B", experience_type="WAGED",
                                       skill_linking_status="PENDING", linking_attempts=MAX_LINKING_ATTEMPTS,
                                       linking_started_at=datetime.now(timezone.utc)),
        ])

        # WHEN reading which experiences are pending and which failed
        # THEN expect only the one that is still being linked to be pending
        assert given_state.pending_skill_experience_ids == ["exp_1"]
        # AND expect the other one to have failed
        assert given_state.failed_skill_experience_ids == ["exp_0"]

    def test_linking_lease_outlives_the_linker_timeout(self):
        # GIVEN the linker timeout and the lease
        # WHEN comparing them
        # THEN expect the lease to leave time to save the result before another worker can claim the experience
        assert LINKING_LEASE_SECONDS > LINKER_TIMEOUT_SECONDS

    def test_to_document_and_from_document_round_trip_with_uuid_dict(self, given_bundle: FlowBundle):
        # GIVEN a populated state
        given_state = _given_full_state(given_bundle)

        # WHEN serialized with to_document and read back with from_document
        actual_doc = given_state.to_document()
        assert isinstance(actual_doc["experiences"], dict)
        assert list(actual_doc["experiences"].keys()) == [given_state.experiences[0].uuid]
        actual_state = ConversationFlowState.from_document(actual_doc)

        # THEN expect the exact same state
        assert actual_state == given_state

    def test_from_document_accepts_legacy_list_and_removed_fields(self, given_bundle: FlowBundle):
        # GIVEN a legacy document whose experiences is a list and has experiences_awaiting_skills and no timestamps
        given_state = _given_full_state(given_bundle)
        given_doc = given_state.model_dump()
        given_doc["experiences_awaiting_skills"] = ["exp_0"]
        given_doc.pop("created_at", None)
        given_doc.pop("updated_at", None)

        # WHEN deserialized with from_document
        actual_state = ConversationFlowState.from_document(given_doc)

        # THEN expect experiences to load cleanly and timestamps to default to None
        assert len(actual_state.experiences) == 1
        assert actual_state.experiences[0].title == "Selling tomatoes"
        assert actual_state.created_at is None
        assert actual_state.updated_at is None

    def test_from_document_restores_creation_order_regardless_of_uuid_key_order(self, given_bundle: FlowBundle):
        # GIVEN a document whose experiences dict has exp_10 and exp_1 before exp_0 (lexicographical UUID order)
        given_state = ConversationFlowState.new(session_id=1, bundle=given_bundle)
        given_exp0 = ConversationFlowExperience(uuid="zzz", experience_id="exp_0", title="First", experience_type="WAGED")
        given_exp1 = ConversationFlowExperience(uuid="mmm", experience_id="exp_1", title="Second", experience_type="WAGED")
        given_exp10 = ConversationFlowExperience(uuid="aaa", experience_id="exp_10", title="Eleventh", experience_type="WAGED")
        given_doc = given_state.to_document()
        given_doc["experiences"] = {
            given_exp10.uuid: given_exp10.model_dump(),
            given_exp1.uuid: given_exp1.model_dump(),
            given_exp0.uuid: given_exp0.model_dump(),
        }

        # WHEN deserialized with from_document
        actual_state = ConversationFlowState.from_document(given_doc)

        # THEN expect creation order (exp_0, exp_1, exp_10) to be restored
        assert [exp.experience_id for exp in actual_state.experiences] == ["exp_0", "exp_1", "exp_10"]

    def test_from_document_ignores_unknown_top_level_and_nested_fields(self, given_bundle: FlowBundle):
        # GIVEN a persisted document with unknown top-level and nested fields (e.g. removed legacy keys)
        given_state = _given_full_state(given_bundle)
        given_doc = given_state.to_document()
        given_doc["unknown_top_level_field"] = "stale"
        given_doc["turn_tracking"]["unknown_nested_field"] = 42
        exp_uuid = given_state.experiences[0].uuid
        given_doc["experiences"][exp_uuid]["ready_for_skill_linking"] = False
        given_doc["experiences"][exp_uuid]["skills_linked"] = False

        # WHEN deserialized with from_document
        actual_state = ConversationFlowState.from_document(given_doc)

        # THEN expect the unknown fields to be ignored and the known state to load cleanly
        assert actual_state == given_state

    def test_from_document_normalizes_naive_linking_started_at_to_utc(self, given_bundle: FlowBundle):
        # GIVEN a document whose experience has a naive MongoDB datetime for linking_started_at
        given_state = _given_full_state(given_bundle)
        given_doc = given_state.to_document()
        exp_uuid = given_state.experiences[0].uuid
        given_doc["experiences"][exp_uuid]["linking_started_at"] = datetime(2026, 12, 24, 10, 0, 0)

        # WHEN deserialized with from_document
        actual_state = ConversationFlowState.from_document(given_doc)

        # THEN expect linking_started_at to be timezone-aware UTC
        assert actual_state.experiences[0].linking_started_at == datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)

    def test_has_active_linking_lease_checks_lease_window(self):
        # GIVEN a reference time
        given_now = datetime(2026, 12, 24, 12, 0, 0, tzinfo=timezone.utc)
        # AND experiences with no lease, an active lease, and an expired lease
        exp_none = ConversationFlowExperience(experience_id="exp_0", title="A", experience_type="WAGED")
        exp_active = ConversationFlowExperience(
            experience_id="exp_1", title="B", experience_type="WAGED",
            linking_started_at=given_now - timedelta(seconds=LINKING_LEASE_SECONDS - 1),
        )
        exp_stale = ConversationFlowExperience(
            experience_id="exp_2", title="C", experience_type="WAGED",
            linking_started_at=given_now - timedelta(seconds=LINKING_LEASE_SECONDS + 1),
        )

        # WHEN checking whether each lease is active
        # THEN expect only the unexpired lease to be active
        assert exp_none.has_active_linking_lease(given_now) is False
        assert exp_active.has_active_linking_lease(given_now) is True
        assert exp_stale.has_active_linking_lease(given_now) is False
