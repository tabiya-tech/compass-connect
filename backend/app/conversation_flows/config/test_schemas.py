# pylint: disable=missing-function-docstring  # test names describe each test
import copy
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.conversation_flows.config.schemas import (
    DEFAULT_GUARDRAILS,
    BreadthConfig,
    ClosingConfig,
    DepthConfig,
    ExperienceTypesConfig,
    FlowConfig,
    GuardrailsConfig,
    OpenerConfig,
    RegionContextConfig,
    StrategyConfig,
)


def _valid_experience_types() -> dict[str, Any]:
    return {
        "kind": "experience_types",
        "schema_version": 1,
        "id": "given_types",
        "version": "1.0.0",
        "types": [
            {"id": "TYPE_A", "description": "the first type"},
            {"id": "TYPE_B", "description": "the second type"},
        ],
        "disambiguation_rules": ["a rule"],
    }


def _valid_region_context() -> dict[str, Any]:
    return {
        "kind": "region_context",
        "schema_version": 1,
        "id": "given_region",
        "version": "1.0.0",
        "locale": "en-KE",
        "region": "Kenya",
        "cultural_framing": "plain English",
        "glossary": {"Term": "Meaning."},
    }


def _valid_strategy() -> dict[str, Any]:
    return {"order": "by_topic", "max_questions": 10, "reserve_questions_after_topics": 2}


def _valid_depth() -> dict[str, Any]:
    return {
        "enabled": True,
        "questions_per_experience": 3,
        "min_questions_before_stop": 1,
        "order": "order_found",
        "fallbacks": ['Tell me more about "{title}".'],
    }


def _valid_flow() -> dict[str, Any]:
    return {
        "kind": "flow",
        "schema_version": 1,
        "id": "given_flow",
        "version": "1.2.3",
        "experience_types": "given_types",
        "title": "Given flow",
        "opener": {"ask_mode": "fixed", "intro": "Hello.", "ask_first_topic": True},
        "closing": {"ask_mode": "fixed", "text": "Thank you."},
        "strategy": _valid_strategy(),
        "topics": [
            {
                "id": "topic_a",
                "label": "topic a",
                "covers": ["TYPE_A"],
                "policy": "skip_if_answered",
                "ask_mode": "fixed",
                "max_discovery_attempts": 2,
                "question": "What about topic a?",
            },
            {
                "id": "topic_b",
                "label": "topic b",
                "covers": ["TYPE_B"],
                "policy": "always_ask",
                "ask_mode": "adapted",
                "max_discovery_attempts": 1,
                "question": "What about topic b?",
            },
        ],
        "depth": _valid_depth(),
        "milestones": {"link_skills": {"trigger": "on_experience_complete", "surface_to_user": True}},
    }


def _breadth_block() -> dict[str, Any]:
    return {"enabled": True, "max_questions": 5, "tasks_per_experience": 3, "ends_early_when": ["agent_done"],
            "fallbacks": ["Is there any other work you have done?"]}


class TestTopLevelSpecs:
    """Tests that apply to every top-level spec kind: identity, versioning, unknown keys and immutability."""

    @pytest.mark.parametrize("given_model, given_data_factory", [
        (ExperienceTypesConfig, _valid_experience_types),
        (RegionContextConfig, _valid_region_context),
        (FlowConfig, _valid_flow),
    ], ids=["experience_types", "region_context", "flow"])
    def test_valid_spec_is_accepted(self, given_model: type[BaseModel], given_data_factory):
        # GIVEN a valid spec
        given_data = given_data_factory()

        # WHEN it is validated
        actual_config = given_model.model_validate(given_data)

        # THEN expect it to keep the given id and version
        assert getattr(actual_config, "id") == given_data["id"]
        assert getattr(actual_config, "version") == given_data["version"]

    @pytest.mark.parametrize("given_model, given_data_factory", [
        (ExperienceTypesConfig, _valid_experience_types),
        (RegionContextConfig, _valid_region_context),
        (FlowConfig, _valid_flow),
    ], ids=["experience_types", "region_context", "flow"])
    def test_unknown_top_level_key_is_rejected(self, given_model: type[BaseModel], given_data_factory):
        # GIVEN a valid spec with a key the schema does not know
        given_data = given_data_factory()
        given_data["unexpected_key"] = "value"

        # WHEN it is validated
        # THEN expect a validation error that names the key
        with pytest.raises(ValidationError, match="unexpected_key"):
            given_model.model_validate(given_data)

    def test_unknown_nested_key_is_rejected(self):
        # GIVEN a valid flow with a typo in a nested block
        given_data = _valid_flow()
        given_data["strategy"]["max_question"] = 5

        # WHEN it is validated
        # THEN expect a validation error that names the key
        with pytest.raises(ValidationError, match="max_question"):
            FlowConfig.model_validate(given_data)

    @pytest.mark.parametrize("given_model, given_data_factory, given_wrong_kind", [
        (ExperienceTypesConfig, _valid_experience_types, "flow"),
        (RegionContextConfig, _valid_region_context, "experience_types"),
        (FlowConfig, _valid_flow, "region_context"),
    ], ids=["experience_types", "region_context", "flow"])
    def test_wrong_kind_is_rejected(self, given_model: type[BaseModel], given_data_factory, given_wrong_kind: str):
        # GIVEN a valid spec with the kind of another spec
        given_data = given_data_factory()
        given_data["kind"] = given_wrong_kind

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="kind"):
            given_model.model_validate(given_data)

    @pytest.mark.parametrize("given_version", ["1.0", "v1.0.0", "1.0.0-beta", "1.0.0.0", ""])
    def test_non_semver_version_is_rejected(self, given_version: str):
        # GIVEN a valid flow whose version is not MAJOR.MINOR.PATCH
        given_data = _valid_flow()
        given_data["version"] = given_version

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="version"):
            FlowConfig.model_validate(given_data)

    def test_unsupported_schema_version_is_rejected(self):
        # GIVEN a valid flow with a schema version the harness does not support
        given_data = _valid_flow()
        given_data["schema_version"] = 2

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="schema_version"):
            FlowConfig.model_validate(given_data)

    @pytest.mark.parametrize("given_id", ["Has-Capitals", "../escape", "with space", ""])
    def test_id_that_is_not_snake_case_is_rejected(self, given_id: str):
        # GIVEN a valid flow whose id is not snake_case
        given_data = _valid_flow()
        given_data["id"] = given_id

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="id"):
            FlowConfig.model_validate(given_data)

    def test_config_models_are_frozen(self):
        # GIVEN a validated flow
        given_flow = FlowConfig.model_validate(_valid_flow())

        # WHEN a top-level field is changed
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="frozen"):
            given_flow.title = "changed"  # type: ignore[misc]
        # AND WHEN a nested field is changed
        # THEN expect a validation error as well
        with pytest.raises(ValidationError, match="frozen"):
            given_flow.strategy.max_questions = 99  # type: ignore[misc]
        # AND expect lists from the YAML to be immutable tuples
        assert isinstance(given_flow.topics, tuple)

    def test_the_region_glossary_cannot_be_changed(self):
        # GIVEN a validated region context
        given_region = RegionContextConfig.model_validate(_valid_region_context())

        # WHEN a glossary item is changed
        # THEN expect a TypeError, so a cached spec cannot drift from its hash
        with pytest.raises(TypeError):
            given_region.glossary["Term"] = "Changed."  # type: ignore[index]
        assert given_region.glossary["Term"] == "Meaning."

    def test_the_region_glossary_round_trips_as_a_plain_dict(self):
        # GIVEN a validated region context
        given_region = RegionContextConfig.model_validate(_valid_region_context())

        # WHEN it is dumped, to Python and to JSON
        actual_python = given_region.model_dump()
        actual_json = given_region.model_dump_json()

        # THEN expect the glossary as a plain dict that validates back to the same config
        assert actual_python["glossary"] == {"Term": "Meaning."}
        assert type(actual_python["glossary"]) is dict  # pylint: disable=unidiomatic-typecheck
        assert RegionContextConfig.model_validate(actual_python) == given_region
        assert RegionContextConfig.model_validate_json(actual_json) == given_region


class TestExperienceTypesConfig:
    """Tests for the experience types catalog invariants."""

    def test_type_ids_are_in_file_order(self):
        # GIVEN valid experience types
        given_data = _valid_experience_types()

        # WHEN they are validated
        actual_config = ExperienceTypesConfig.model_validate(given_data)

        # THEN expect type_ids to list the declared ids in file order
        assert actual_config.type_ids == ("TYPE_A", "TYPE_B")

    def test_duplicate_type_ids_are_rejected(self):
        # GIVEN experience types that declare the same id twice
        given_data = _valid_experience_types()
        given_data["types"].append({"id": "TYPE_A", "description": "again"})

        # WHEN they are validated
        # THEN expect a validation error that names the duplicate
        with pytest.raises(ValidationError, match="unique.*TYPE_A"):
            ExperienceTypesConfig.model_validate(given_data)

    def test_reserved_unknown_type_is_rejected(self):
        # GIVEN experience types that declare the reserved UNKNOWN type
        given_data = _valid_experience_types()
        given_data["types"].append({"id": "UNKNOWN", "description": "not known"})

        # WHEN they are validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="UNKNOWN.*reserved"):
            ExperienceTypesConfig.model_validate(given_data)

    def test_empty_types_are_rejected(self):
        # GIVEN experience types with no types
        given_data = _valid_experience_types()
        given_data["types"] = []

        # WHEN they are validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="types"):
            ExperienceTypesConfig.model_validate(given_data)


class TestOpenerConfig:
    """Tests that the opener has exactly one question source."""

    @pytest.mark.parametrize("given_opener", [
        {"ask_mode": "fixed", "ask_first_topic": True},
        {"ask_mode": "adapted", "question": "What do you do?"},
        {"ask_mode": "adapted", "ask_first_topic": False, "question": "What do you do?"},
    ], ids=["ask_first_topic", "question", "question_with_explicit_false"])
    def test_exactly_one_question_source_is_accepted(self, given_opener: dict[str, Any]):
        # GIVEN an opener with exactly one question source
        # WHEN it is validated
        actual_opener = OpenerConfig.model_validate(given_opener)

        # THEN expect it to be accepted
        assert actual_opener.ask_mode == given_opener["ask_mode"]

    @pytest.mark.parametrize("given_opener", [
        {"ask_mode": "fixed", "ask_first_topic": True, "question": "What do you do?"},
        {"ask_mode": "fixed"},
        {"ask_mode": "fixed", "ask_first_topic": False},
    ], ids=["both", "neither", "explicit_false_and_no_question"])
    def test_zero_or_two_question_sources_are_rejected(self, given_opener: dict[str, Any]):
        # GIVEN an opener with zero or two question sources
        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="exactly one"):
            OpenerConfig.model_validate(given_opener)


class TestStrategyConfig:
    """Tests for the strategy block and its question budget."""

    @pytest.mark.parametrize("given_reserve", [None, 0, 9], ids=["disabled", "zero", "just_below_max"])
    def test_reserve_below_max_questions_is_accepted(self, given_reserve: int | None):
        # GIVEN a strategy whose reserve is below its budget of 10 (or disabled)
        given_data = {**_valid_strategy(), "reserve_questions_after_topics": given_reserve}

        # WHEN it is validated
        actual_strategy = StrategyConfig.model_validate(given_data)

        # THEN expect it to keep the given reserve
        assert actual_strategy.reserve_questions_after_topics == given_reserve

    @pytest.mark.parametrize("given_reserve", [10, 11], ids=["equal", "above"])
    def test_reserve_not_below_max_questions_is_rejected(self, given_reserve: int):
        # GIVEN a strategy whose reserve is not below its budget of 10
        given_data = {**_valid_strategy(), "reserve_questions_after_topics": given_reserve}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="less than max_questions"):
            StrategyConfig.model_validate(given_data)

    def test_optional_blocks_default_to_none(self):
        # GIVEN a strategy with only the required keys
        given_data = {"order": "by_topic", "max_questions": 5}

        # WHEN it is validated
        actual_strategy = StrategyConfig.model_validate(given_data)

        # THEN expect the optional blocks to be None
        assert actual_strategy.reserve_questions_after_topics is None
        assert actual_strategy.clarify_unknown_type is None
        assert actual_strategy.topic_follow_up is None

    def test_unknown_order_is_rejected(self):
        # GIVEN a strategy with an order the harness does not know
        given_data = {**_valid_strategy(), "order": "random"}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="order"):
            StrategyConfig.model_validate(given_data)


class TestDepthConfig:
    """Tests for the depth phase invariants."""

    def test_valid_depth_is_accepted(self):
        # GIVEN a valid depth block
        given_data = _valid_depth()

        # WHEN it is validated
        actual_depth = DepthConfig.model_validate(given_data)

        # THEN expect it to keep the given values
        assert actual_depth.questions_per_experience == given_data["questions_per_experience"]

    def test_min_questions_before_stop_equal_to_questions_per_experience_is_accepted(self):
        # GIVEN a depth block where min_questions_before_stop equals questions_per_experience
        given_data = {**_valid_depth(), "questions_per_experience": 3, "min_questions_before_stop": 3}

        # WHEN it is validated
        actual_depth = DepthConfig.model_validate(given_data)

        # THEN expect it to be accepted
        assert actual_depth.min_questions_before_stop == 3

    def test_min_questions_before_stop_above_questions_per_experience_is_rejected(self):
        # GIVEN a depth block where min_questions_before_stop exceeds questions_per_experience
        given_data = {**_valid_depth(), "questions_per_experience": 3, "min_questions_before_stop": 4}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="min_questions_before_stop"):
            DepthConfig.model_validate(given_data)

    def test_priority_types_with_priority_types_order_is_accepted(self):
        # GIVEN a depth block ordered by priority types that lists them
        given_data = {**_valid_depth(), "order": "priority_types", "priority_types": ["TYPE_B"]}

        # WHEN it is validated
        actual_depth = DepthConfig.model_validate(given_data)

        # THEN expect it to keep the priority types
        assert actual_depth.priority_types == ("TYPE_B",)

    @pytest.mark.parametrize("given_order, given_priority_types", [
        ("priority_types", None),
        ("priority_types", []),
        ("order_found", ["TYPE_A"]),
        ("most_tasks_first", ["TYPE_A"]),
    ], ids=["priority_order_without_types", "priority_order_with_empty_types", "order_found_with_types", "most_tasks_first_with_types"])
    def test_priority_types_without_matching_order_is_rejected(self, given_order: str, given_priority_types: list[str] | None):
        # GIVEN a depth block where priority_types and order disagree
        given_data = {**_valid_depth(), "order": given_order, "priority_types": given_priority_types}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="priority_types"):
            DepthConfig.model_validate(given_data)

    def test_fallback_without_title_placeholder_is_rejected(self):
        # GIVEN a depth block with a fallback that does not mention the experience title
        given_data = {**_valid_depth(), "fallbacks": ['Tell me more about "{title}".', "Tell me more."]}

        # WHEN it is validated
        # THEN expect a validation error that names the fallback
        with pytest.raises(ValidationError, match="Tell me more."):
            DepthConfig.model_validate(given_data)


    def test_enabled_depth_without_fallbacks_is_rejected(self):
        # GIVEN an enabled depth block that sets no fallbacks
        given_data = {**_valid_depth(), "fallbacks": []}

        # WHEN it is validated
        # THEN expect a validation error, because the harness has no fallback text of its own
        with pytest.raises(ValidationError, match="at least one fallback"):
            DepthConfig.model_validate(given_data)

    def test_disabled_depth_without_fallbacks_is_accepted(self):
        # GIVEN a disabled depth block that sets no fallbacks
        given_data = {**_valid_depth(), "enabled": False}
        del given_data["fallbacks"]

        # WHEN it is validated
        actual_depth = DepthConfig.model_validate(given_data)

        # THEN expect it to have no fallbacks
        assert actual_depth.fallbacks == ()


class TestBreadthConfig:
    """Tests for the breadth phase invariants."""

    def test_enabled_breadth_without_fallbacks_is_rejected(self):
        # GIVEN an enabled breadth block that sets no fallbacks
        given_data = _breadth_block()
        del given_data["fallbacks"]

        # WHEN it is validated
        # THEN expect a validation error, because the harness has no fallback text of its own
        with pytest.raises(ValidationError, match="at least one fallback"):
            BreadthConfig.model_validate(given_data)

    def test_disabled_breadth_without_fallbacks_is_accepted(self):
        # GIVEN a disabled breadth block that sets no fallbacks
        given_data = {**_breadth_block(), "enabled": False}
        del given_data["fallbacks"]

        # WHEN it is validated
        actual_breadth = BreadthConfig.model_validate(given_data)

        # THEN expect it to have no fallbacks
        assert actual_breadth.fallbacks == ()

    def test_blank_fallback_is_rejected(self):
        # GIVEN a breadth block with a blank fallback
        given_data = {**_breadth_block(), "fallbacks": ["   ", "Is there any other work you have done?"]}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="must not be blank"):
            BreadthConfig.model_validate(given_data)


class TestClosingConfig:
    """Tests for the closing message, which the guardrails also fall back to."""

    @pytest.mark.parametrize("given_text", ["", "   "], ids=["empty", "whitespace"])
    def test_blank_closing_text_is_rejected(self, given_text: str):
        # GIVEN a closing block whose text is blank
        given_data = {"ask_mode": "fixed", "text": given_text}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="must not be blank"):
            ClosingConfig.model_validate(given_data)


class TestFlowConfig:
    """Tests for the flow-level invariants and derived properties."""

    def test_ask_first_topic_with_topics_is_accepted(self):
        # GIVEN a valid flow whose opener asks the first topic
        given_data = _valid_flow()

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect the opener to ask the first topic
        assert actual_flow.opener.ask_first_topic is True

    def test_ask_first_topic_without_topics_is_rejected(self):
        # GIVEN a flow whose opener asks the first topic, but that has no topics
        given_data = _valid_flow()
        given_data["topics"] = []

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="ask_first_topic requires"):
            FlowConfig.model_validate(given_data)

    def test_opener_question_without_topics_is_accepted(self):
        # GIVEN a flow with its own opening question and no topics
        given_data = _valid_flow()
        given_data["opener"] = {"ask_mode": "adapted", "question": "What do you do?"}
        given_data["topics"] = []

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect it to have no topics
        assert actual_flow.topic_ids == ()

    def test_breadth_first_with_enabled_breadth_is_accepted(self):
        # GIVEN a breadth-first flow with an enabled breadth block
        given_data = _valid_flow()
        given_data["strategy"]["order"] = "breadth_first"
        given_data["breadth"] = _breadth_block()

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect breadth to be active
        assert actual_flow.breadth_active is True

    @pytest.mark.parametrize("given_order, given_breadth", [
        ("breadth_first", None),
        ("breadth_first", {**_breadth_block(), "enabled": False}),
        ("by_topic", _breadth_block()),
        ("one_experience_at_a_time", _breadth_block()),
    ], ids=["breadth_first_without_breadth", "breadth_first_with_disabled_breadth",
            "by_topic_with_breadth", "one_experience_at_a_time_with_breadth"])
    def test_breadth_active_without_breadth_first_order_is_rejected(self, given_order: str, given_breadth: dict[str, Any] | None):
        # GIVEN a flow where breadth being active and the breadth_first order disagree
        given_data = _valid_flow()
        given_data["strategy"]["order"] = given_order
        given_data["breadth"] = copy.deepcopy(given_breadth)

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="breadth must be enabled iff"):
            FlowConfig.model_validate(given_data)

    def test_disabled_breadth_with_by_topic_order_is_accepted(self):
        # GIVEN a by_topic flow that keeps a disabled breadth block around
        given_data = _valid_flow()
        given_data["breadth"] = {**_breadth_block(), "enabled": False}

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect breadth not to be active
        assert actual_flow.breadth_active is False

    def test_duplicate_topic_ids_are_rejected(self):
        # GIVEN a flow with two topics that share an id
        given_data = _valid_flow()
        given_data["topics"][1]["id"] = given_data["topics"][0]["id"]

        # WHEN it is validated
        # THEN expect a validation error that names the duplicate
        with pytest.raises(ValidationError, match="unique.*topic_a"):
            FlowConfig.model_validate(given_data)

    def test_topic_ids_are_in_file_order(self):
        # GIVEN a valid flow
        given_data = _valid_flow()

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect topic_ids to list the topics in file order
        assert actual_flow.topic_ids == ("topic_a", "topic_b")

    @pytest.mark.parametrize("given_depth, expected_depth_active", [
        (_valid_depth(), True),
        ({**_valid_depth(), "enabled": False}, False),
        (None, False),
    ], ids=["enabled", "disabled", "missing"])
    def test_depth_active_follows_the_depth_block(self, given_depth: dict[str, Any] | None, expected_depth_active: bool):
        # GIVEN a flow with the given depth block
        given_data = _valid_flow()
        given_data["depth"] = copy.deepcopy(given_depth)

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect depth_active to match the block
        assert actual_flow.depth_active is expected_depth_active

    def test_optional_blocks_default_to_none_and_orchestrator_defaults(self):
        # GIVEN a flow without the optional blocks or the experience_types reference
        given_data = _valid_flow()
        for given_key in ("experience_types", "depth"):
            del given_data[given_key]

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect the optional blocks to be None
        assert actual_flow.breadth is None
        assert actual_flow.depth is None
        assert actual_flow.guardrails is None
        assert actual_flow.models is None
        # AND expect the flow to use the default experience types
        assert actual_flow.experience_types == "compass_work_types"
        # AND expect the effective guardrails to be the harness defaults
        assert actual_flow.effective_guardrails == DEFAULT_GUARDRAILS
        assert DEFAULT_GUARDRAILS.max_questions_per_message == 1
        assert DEFAULT_GUARDRAILS.prevent_repeat_questions is True
        assert DEFAULT_GUARDRAILS.on_violation == "retry_once_then_fallback"

    def test_skills_are_linked_during_the_turn_unless_the_flow_says_otherwise(self):
        # GIVEN a flow whose link_skills milestone does not say how to link
        given_data = _valid_flow()

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect the skills to be linked during the turn, as before the option existed
        assert actual_flow.milestones.link_skills.execution == "blocking"

    def test_skills_can_be_linked_in_the_background(self):
        # GIVEN a flow that links skills in the background
        given_data = _valid_flow()
        given_data["milestones"]["link_skills"]["execution"] = "background"

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect it to be kept
        assert actual_flow.milestones.link_skills.execution == given_data["milestones"]["link_skills"]["execution"]

    def test_guardrails_override_the_orchestrator_defaults(self):
        # GIVEN a flow that overrides some guardrails and leaves others out
        given_data = _valid_flow()
        given_data["guardrails"] = {"max_questions_per_message": None, "on_violation": "repair"}

        # WHEN it is validated
        actual_flow = FlowConfig.model_validate(given_data)

        # THEN expect the overrides to be used
        assert actual_flow.effective_guardrails.max_questions_per_message is None
        assert actual_flow.effective_guardrails.on_violation == "repair"
        # AND expect the keys left out to keep the harness defaults
        assert actual_flow.effective_guardrails.prevent_repeat_questions is GuardrailsConfig().prevent_repeat_questions

    @pytest.mark.parametrize("given_path, given_bad_value", [
        (("topics", 0, "policy"), "sometimes"),
        (("topics", 0, "ask_mode"), "free"),
        (("milestones", "link_skills", "trigger"), "always"),
        (("milestones", "link_skills", "execution"), "later"),
        (("depth", "order"), "random"),
        (("opener", "ask_mode"), "verbatim"),
    ], ids=["topic_policy", "topic_ask_mode", "link_skills_trigger", "link_skills_execution", "depth_order",
            "opener_ask_mode"])
    def test_unknown_enum_value_is_rejected(self, given_path: tuple, given_bad_value: str):
        # GIVEN a valid flow with an enum-like value the harness does not know
        given_data = _valid_flow()
        given_parent = given_data
        for given_key in given_path[:-1]:
            given_parent = given_parent[given_key]
        given_parent[given_path[-1]] = given_bad_value

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match=str(given_path[-1])):
            FlowConfig.model_validate(given_data)

    def test_unknown_breadth_end_condition_is_rejected(self):
        # GIVEN a breadth-first flow with an end condition the harness does not know
        given_data = _valid_flow()
        given_data["strategy"]["order"] = "breadth_first"
        given_data["breadth"] = {**_breadth_block(), "ends_early_when": ["agent_done", "user_bored"]}

        # WHEN it is validated
        # THEN expect a validation error
        with pytest.raises(ValidationError, match="ends_early_when"):
            FlowConfig.model_validate(given_data)
