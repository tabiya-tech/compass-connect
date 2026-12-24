# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for MongoDB filter-condition parity in ``app.store._utils``."""
from datetime import datetime, timezone

from app.application_state import StateUpdate
from app.store._utils import apply_state_update_to_dict, matches_filter_conditions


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

    def test_apply_state_update_to_dict_returns_false_for_empty_update(self):
        # GIVEN a document and a StateUpdate with no set_fields or unset_fields
        given_doc = {"a": 1}
        given_update = StateUpdate(collection="conversation_flow_state")

        # WHEN applied
        # THEN it returns False
        assert apply_state_update_to_dict(given_doc, given_update) is False
