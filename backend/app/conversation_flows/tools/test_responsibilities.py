# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_experience, make_state
from app.conversation_flows.state import AddResponsibilitiesCall, ConversationFlowState, ToolResult
from app.conversation_flows.tools.responsibilities import (
    add_responsibilities,
    dedupe_responsibilities,
    responsibility_key,
)

WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
SELF = "SELF_EMPLOYMENT"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _call(state: ConversationFlowState, bundle: FlowBundle, call: AddResponsibilitiesCall) -> ToolResult:
    """Run the tool with the bundle's pinned types and flow."""
    return add_responsibilities(state, call, types=bundle.experience_types.config, flow=bundle.flow.config)


class TestResponsibilityKey:
    """Tests for the key two responsibilities are compared on."""

    @pytest.mark.parametrize("given_responsibility, expected", [
        ("I sell tomatoes", "i sell tomatoes"),
        ("  I SELL   tomatoes  ", "i sell tomatoes"),
        ("I sell tomatoes.", "i sell tomatoes"),
        ("I develop C++ apps", "i develop c++ apps"),
    ], ids=["plain", "whitespace-and-case", "trailing-full-stop", "inner-punctuation"])
    def test_folds_case_and_whitespace_and_drops_trailing_punctuation(self, given_responsibility: str,
                                                                      expected: str):
        # GIVEN a responsibility as the Extractor wrote it
        # WHEN its key is computed
        actual = responsibility_key(given_responsibility)

        # THEN expect the punctuation inside it to be kept
        assert actual == expected


class TestDedupeResponsibilities:
    """Tests for the dedup rule every tool uses."""

    def test_drops_duplicates_and_blanks_and_keeps_order(self):
        # GIVEN one existing responsibility and incoming ones that repeat it, each other, or say nothing
        given_existing = ["I sell tomatoes"]
        given_incoming = ["I count the money", "i SELL tomatoes.", "I count  the money", "   ", "I clean the stall"]

        # WHEN they are deduped
        actual = dedupe_responsibilities(given_existing, given_incoming)

        # THEN expect only the new ones, once each, in their original order
        assert actual == ["I count the money", "I clean the stall"]

class TestAddResponsibilities:
    """Tests for adding responsibilities to an experience already in the ledger."""

    def test_keeps_responsibilities_that_differ_only_in_punctuation_inside_them(self, given_bundle: FlowBundle):
        # GIVEN an experience that already lists a C++ responsibility
        given_state = make_state(given_bundle, experiences=[
            make_experience("Software developer", WAGED, responsibilities=["I develop C++ applications"])])

        # WHEN a C# responsibility is added
        _call(given_state, given_bundle, AddResponsibilitiesCall(
            experience_id="exp_0", responsibilities=["I develop C# applications"]))

        # THEN expect both to be kept
        assert given_state.experiences[0].responsibilities == [
            "I develop C++ applications", "I develop C# applications"]

    def test_treats_a_trailing_full_stop_as_the_same_responsibility(self, given_bundle: FlowBundle):
        # GIVEN an experience that already lists one responsibility
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling tomatoes", SELF, responsibilities=["I sell tomatoes"])])

        # WHEN the same responsibility is reported again as a sentence
        _call(given_state, given_bundle, AddResponsibilitiesCall(
            experience_id="exp_0", responsibilities=["I sell tomatoes."]))

        # THEN expect no duplicate
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes"]

    def test_appends_only_the_responsibilities_that_are_new(self, given_bundle: FlowBundle):
        # GIVEN an experience that already lists one responsibility
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling tomatoes", SELF, responsibilities=["I sell tomatoes"])])

        # WHEN that responsibility is reported again alongside a new one
        actual_result = _call(given_state, given_bundle, AddResponsibilitiesCall(
            experience_id="exp_0", responsibilities=["i  sell TOMATOES", "I count the money"]))

        # THEN expect only the new one to be appended
        assert actual_result.ok is True
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes", "I count the money"]

    def test_returns_an_error_for_an_experience_id_that_does_not_exist(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN responsibilities are added to an id the Extractor made up
        actual_result = _call(given_state, given_bundle, AddResponsibilitiesCall(
            experience_id="exp_99", responsibilities=["I count the money"]))

        # THEN expect the call to be refused and the ledger left alone
        assert actual_result.ok is False
        assert "exp_99" in (actual_result.error or "")
        assert given_state.experiences[0].responsibilities == []
