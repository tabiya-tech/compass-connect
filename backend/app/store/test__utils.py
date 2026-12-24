# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for MongoDB filter-condition parity in ``app.store._utils``."""
from datetime import datetime, timezone

import pytest

from app.application_state import StateUpdate
from app.store._utils import apply_dot_path_push, apply_state_update_to_dict, matches_filter_conditions


class TestMatchesFilterConditions:
    """Tests for MongoDB-style filter evaluation on dict documents."""

    def test_eq_none_and_direct_none_match_missing_and_null_keys(self):
        # GIVEN a document with a null key, a non-null key, and an absent key
        given_doc = {"a": None, "b": "value"}

        # WHEN matching with $eq: None or direct None equality
        # THEN both null and missing keys match, while non-null keys do not
        assert matches_filter_conditions(given_doc, {"a": {"$eq": None}}) is True
        assert matches_filter_conditions(given_doc, {"missing": {"$eq": None}}) is True
        assert matches_filter_conditions(given_doc, {"b": {"$eq": None}}) is False

        assert matches_filter_conditions(given_doc, {"a": None}) is True
        assert matches_filter_conditions(given_doc, {"missing": None}) is True
        assert matches_filter_conditions(given_doc, {"b": None}) is False

    def test_ne_none_matches_only_existing_non_null_keys(self):
        # GIVEN a document with a null key, a non-null key, and an absent key
        given_doc = {"a": None, "b": "value"}

        # WHEN matching with $ne: None
        # THEN only existing non-null keys match
        assert matches_filter_conditions(given_doc, {"b": {"$ne": None}}) is True
        assert matches_filter_conditions(given_doc, {"a": {"$ne": None}}) is False
        assert matches_filter_conditions(given_doc, {"missing": {"$ne": None}}) is False

    def test_lt_returns_false_on_incompatible_types(self):
        # GIVEN a document with incompatible types for $lt comparison
        given_doc = {
            "text": "not-a-number",
            "aware": datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc),
            "bad_iso": "not-a-date",
        }

        # WHEN comparing incompatible types with $lt
        # THEN expect False rather than TypeError
        assert matches_filter_conditions(given_doc, {"text": {"$lt": 10}}) is False
        assert matches_filter_conditions(given_doc, {"aware": {"$lt": datetime(2026, 12, 24, 13, 0)}}) is False
        assert matches_filter_conditions(
            given_doc,
            {"bad_iso": {"$lt": datetime(2026, 12, 24, 13, 0, tzinfo=timezone.utc)}},
        ) is False

    def test_array_element_dot_path_traversal_matches_mongodb_semantics(self):
        # GIVEN documents with populated, empty, and missing arrays
        given_populated = {"explored_experiences": [{"uuid": "u1"}, {"uuid": "u2"}]}
        given_empty = {"explored_experiences": []}
        given_missing = {}

        # WHEN matching with $ne on an array element dot-path
        # THEN it is False only when an element matches that value
        assert matches_filter_conditions(given_populated, {"explored_experiences.uuid": {"$ne": "u1"}}) is False
        assert matches_filter_conditions(given_populated, {"explored_experiences.uuid": {"$ne": "u3"}}) is True
        assert matches_filter_conditions(given_empty, {"explored_experiences.uuid": {"$ne": "u1"}}) is True
        assert matches_filter_conditions(given_missing, {"explored_experiences.uuid": {"$ne": "u1"}}) is True

        # WHEN matching with $eq on an array element dot-path
        # THEN it is True only when an element matches that value
        assert matches_filter_conditions(given_populated, {"explored_experiences.uuid": {"$eq": "u2"}}) is True
        assert matches_filter_conditions(given_populated, {"explored_experiences.uuid": {"$eq": "u3"}}) is False
        assert matches_filter_conditions(given_empty, {"explored_experiences.uuid": {"$eq": "u1"}}) is False
        assert matches_filter_conditions(given_missing, {"explored_experiences.uuid": {"$eq": "u1"}}) is False

    def test_array_element_dot_path_eq_none_matches_missing_field_in_element(self):
        # GIVEN arrays where one element is missing the leaf key, vs all elements having it
        given_partial_missing = {"explored_experiences": [{"uuid": "u1"}, {}]}
        given_all_present = {"explored_experiences": [{"uuid": "u1"}, {"uuid": "u2"}]}

        # WHEN matching with $eq: None / $ne: None / $exists: True
        # THEN behavior matches MongoDB
        assert matches_filter_conditions(given_partial_missing, {"explored_experiences.uuid": {"$eq": None}}) is True
        assert matches_filter_conditions(given_partial_missing, {"explored_experiences.uuid": {"$ne": None}}) is False
        assert matches_filter_conditions(given_partial_missing, {"explored_experiences.uuid": {"$exists": True}}) is True
        assert matches_filter_conditions(given_all_present, {"explored_experiences.uuid": {"$eq": None}}) is False
        assert matches_filter_conditions(given_all_present, {"explored_experiences.uuid": {"$ne": None}}) is True

    def test_apply_state_update_to_dict_returns_false_for_empty_update(self):
        # GIVEN a document and a StateUpdate with no set_fields, unset_fields, or push_fields
        given_doc = {"a": 1}
        given_update = StateUpdate(collection="conversation_flow_state")

        # WHEN applied
        # THEN it returns False
        assert apply_state_update_to_dict(given_doc, given_update) is False

    def test_apply_dot_path_push_creates_or_appends_list_and_rejects_non_list(self):
        # GIVEN a document without the target list
        given_doc: dict = {}

        # WHEN pushing onto a missing path
        apply_dot_path_push(given_doc, "nested.items", {"uuid": "u1"})
        # THEN the intermediate dict and list are created with the pushed value
        assert given_doc == {"nested": {"items": [{"uuid": "u1"}]}}

        # WHEN pushing onto an existing list
        apply_dot_path_push(given_doc, "nested.items", {"uuid": "u2"})
        # THEN the value is appended
        assert given_doc == {"nested": {"items": [{"uuid": "u1"}, {"uuid": "u2"}]}}

        # WHEN pushing onto a non-list field
        # THEN TypeError is raised
        given_doc["scalar"] = "not-a-list"
        with pytest.raises(TypeError, match="Cannot \\$push to non-list"):
            apply_dot_path_push(given_doc, "scalar", "x")

    def test_apply_state_update_to_dict_applies_push_fields_when_filter_matches(self):
        # GIVEN a document with an empty explored_experiences list
        given_doc = {"explored_experiences": []}
        given_update = StateUpdate(
            collection="explore_experiences_director_state",
            push_fields={"explored_experiences": {"uuid": "u1"}},
            filter_conditions={"explored_experiences.uuid": {"$ne": "u1"}},
        )

        # WHEN applied the first time
        assert apply_state_update_to_dict(given_doc, given_update) is True
        # THEN the entry is appended
        assert given_doc == {"explored_experiences": [{"uuid": "u1"}]}

        # WHEN applied a second time
        # THEN the filter rejects it so no duplicate is appended
        assert apply_state_update_to_dict(given_doc, given_update) is False
        assert given_doc == {"explored_experiences": [{"uuid": "u1"}]}
