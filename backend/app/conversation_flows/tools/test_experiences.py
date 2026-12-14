# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_experience, make_state
from app.conversation_flows.state import (
    AddExperienceCall,
    AddResponsibilitiesCall,
    HarnessSessionState,
    UpdateExperienceCall,
)
from app.conversation_flows.tools.experiences import (
    add_experience,
    add_responsibilities,
    normalize_title,
    update_experience,
)

WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
SELF = "SELF_EMPLOYMENT"
UNPAID = "UNSEEN_UNPAID"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _call(state: HarnessSessionState, bundle: FlowBundle, call):
    """Run one tool call with the bundle's pinned types and flow."""
    handlers = {
        AddExperienceCall: add_experience,
        AddResponsibilitiesCall: add_responsibilities,
        UpdateExperienceCall: update_experience,
    }
    return handlers[type(call)](state, call, types=bundle.experience_types.config, flow=bundle.flow.config)


class TestNormalizeTitle:
    """Tests for the title key the merge check compares on."""

    @pytest.mark.parametrize("given_title, expected", [
        ("Selling tomatoes", "selling tomatoes"),
        ("  Selling   TOMATOES  ", "selling tomatoes"),
        ("Selling tomatoes.", "selling tomatoes"),
        ("Shop assistant (part-time)", "shop assistant part time"),
        ("", ""),
        ("!!!", ""),
    ], ids=["plain", "whitespace", "trailing-punctuation", "brackets-and-hyphen", "empty", "punctuation-only"])
    def test_lowercases_trims_and_strips_punctuation(self, given_title: str, expected: str):
        # GIVEN a title as the Extractor wrote it
        # WHEN it is normalized
        actual = normalize_title(given_title)

        # THEN expect a lowercase, punctuation-free, single-spaced key
        assert actual == expected


class TestAddExperience:
    """Tests for recording a new experience."""

    def test_creates_an_experience_with_the_active_topic_and_a_new_id(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger while the interview is on the second topic
        given_state = make_state(given_bundle, active_topic_index=1)

        # WHEN an experience is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF, responsibilities=["I sell tomatoes"]))

        # THEN expect it to be recorded under the active topic, still being collected
        assert actual_result.ok is True
        assert actual_result.experience_id == "exp_0"
        actual_experience = given_state.experiences[0]
        assert actual_experience.title == "Selling tomatoes"
        assert actual_experience.normalized_title == "selling tomatoes"
        assert actual_experience.experience_type == SELF
        assert actual_experience.responsibilities == ["I sell tomatoes"]
        assert actual_experience.reported_under_topic_id == "own_account"
        assert actual_experience.status == "COLLECTING"

    def test_records_no_topic_when_the_interview_is_past_the_last_topic(self, given_bundle: FlowBundle):
        # GIVEN an interview whose active topic index is past the end of the topic list
        given_state = make_state(given_bundle, active_topic_index=99)

        # WHEN an experience is reported
        _call(given_state, given_bundle, AddExperienceCall(title="Selling tomatoes", experience_type=SELF))

        # THEN expect the experience to belong to no topic
        assert given_state.experiences[0].reported_under_topic_id is None

    def test_accepts_the_reserved_unknown_type(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience of a type the Extractor could not pin down is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Helping at the farm", experience_type="UNKNOWN"))

        # THEN expect it to be recorded
        assert actual_result.ok is True
        assert given_state.experiences[0].experience_type == "UNKNOWN"

    def test_rejects_a_type_that_is_not_in_the_catalog(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience with a made-up type is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type="MADE_UP_TYPE"))

        # THEN expect the call to be refused and nothing recorded
        assert actual_result.ok is False
        assert "MADE_UP_TYPE" in actual_result.error
        assert not given_state.experiences

    def test_dedupes_the_responsibilities_it_is_given(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience is reported with the same responsibility written three ways
        _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF,
            responsibilities=["I sell tomatoes", "I SELL  tomatoes", "I count the money", "   "]))

        # THEN expect one entry per distinct responsibility
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes", "I count the money"]


class TestAddExperienceTitleMerge:
    """Tests for the deterministic title-merge check that keeps duplicates out of the ledger."""

    def test_merges_into_an_experience_with_the_same_normalized_title(self, given_bundle: FlowBundle):
        # GIVEN a ledger with "Selling tomatoes"
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling tomatoes", SELF, responsibilities=["I sell tomatoes"])])

        # WHEN the same job is reported again, differently punctuated, with a new responsibility
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="selling TOMATOES.", experience_type=SELF, responsibilities=["I count the money"]))

        # THEN expect the responsibility to land on the existing experience, with no duplicate created
        assert actual_result.ok is True
        assert actual_result.experience_id == "exp_0"
        assert len(given_state.experiences) == 1
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes", "I count the money"]

    def test_merges_when_one_titles_words_are_a_subset_of_the_others(self, given_bundle: FlowBundle):
        # GIVEN a ledger with "Selling tomatoes at the market"
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling tomatoes at the market", SELF)])

        # WHEN the person restates it more briefly
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF, responsibilities=["I count the money"]))

        # THEN expect it to merge into the longer one
        assert actual_result.experience_id == "exp_0"
        assert len(given_state.experiences) == 1

    def test_merges_an_unknown_type_into_a_known_one_and_keeps_the_known_type(self, given_bundle: FlowBundle):
        # GIVEN a ledger with an experience whose type was never pinned down
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", "UNKNOWN")])

        # WHEN the same job is reported again, this time with a known type
        _call(given_state, given_bundle, AddExperienceCall(title="Selling tomatoes", experience_type=SELF))

        # THEN expect the merge to resolve the type
        assert len(given_state.experiences) == 1
        assert given_state.experiences[0].experience_type == SELF

    def test_merges_a_known_type_into_an_unknown_one_without_losing_it(self, given_bundle: FlowBundle):
        # GIVEN a ledger with a known-type experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN the same job is reported again with an unresolved type
        _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type="UNKNOWN", responsibilities=["I count the money"]))

        # THEN expect the known type to stand
        assert len(given_state.experiences) == 1
        assert given_state.experiences[0].experience_type == SELF
        assert given_state.experiences[0].responsibilities == ["I count the money"]

    def test_creates_a_new_experience_when_the_types_do_not_fit_together(self, given_bundle: FlowBundle):
        # GIVEN a ledger with paid shop work
        given_state = make_state(given_bundle, experiences=[make_experience("Shop assistant", WAGED)])

        # WHEN the same title is reported as a different, incompatible kind of work
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Shop assistant", experience_type=SELF))

        # THEN expect a second experience, because these are two different jobs
        assert actual_result.experience_id == "exp_1"
        assert len(given_state.experiences) == 2

    def test_creates_a_new_experience_for_an_unrelated_title(self, given_bundle: FlowBundle):
        # GIVEN a ledger with "Selling tomatoes"
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN a different job is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Washing cars", experience_type=SELF))

        # THEN expect a second experience
        assert actual_result.experience_id == "exp_1"
        assert len(given_state.experiences) == 2

    def test_creates_a_new_experience_when_the_title_normalizes_to_nothing(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN an experience whose title is only punctuation is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(title="???", experience_type=SELF))

        # THEN expect it not to merge into an unrelated experience
        assert actual_result.experience_id == "exp_1"

    def test_does_not_merge_into_an_experience_whose_title_normalizes_to_nothing(self, given_bundle: FlowBundle):
        # GIVEN a ledger with an experience whose title is only punctuation
        given_state = make_state(given_bundle, experiences=[make_experience("???", SELF)])

        # WHEN a real job is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF))

        # THEN expect a new experience rather than a merge
        assert actual_result.experience_id == "exp_1"


class TestAddResponsibilities:
    """Tests for adding responsibilities to an experience already in the ledger."""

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
        assert "exp_99" in actual_result.error
        assert given_state.experiences[0].responsibilities == []


class TestUpdateExperience:
    """Tests for correcting an experience, and for folding one into another."""

    def test_changes_the_title_and_the_type(self, given_bundle: FlowBundle):
        # GIVEN an experience whose type was never pinned down
        given_state = make_state(given_bundle, experiences=[make_experience("Helping out", "UNKNOWN")])

        # WHEN a later answer resolves both the title and the type
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", title="Helping at my uncle's shop", experience_type=SELF))

        # THEN expect both to be updated, with the normalized title kept in step
        assert actual_result.ok is True
        actual_experience = given_state.experiences[0]
        assert actual_experience.title == "Helping at my uncle's shop"
        assert actual_experience.normalized_title == "helping at my uncle s shop"
        assert actual_experience.experience_type == SELF

    def test_merges_one_experience_into_another_and_removes_the_source(self, given_bundle: FlowBundle):
        # GIVEN two experiences that turned out to be the same job
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling at the market", SELF, responsibilities=["I sell tomatoes"]),
            make_experience("Market stall", SELF, responsibilities=["I count the money", "I sell tomatoes"]),
        ])
        given_state.experiences[1].questions_and_answers = [("What did you do?", "I ran a stall")]

        # WHEN the second is merged into the first
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_1", merge_into_id="exp_0"))

        # THEN expect one experience left, holding both sets of responsibilities and the question history
        assert actual_result.ok is True
        assert actual_result.experience_id == "exp_0"
        assert [exp.experience_id for exp in given_state.experiences] == ["exp_0"]
        assert given_state.experiences[0].responsibilities == ["I sell tomatoes", "I count the money"]
        assert given_state.experiences[0].questions_and_answers == [("What did you do?", "I ran a stall")]

    def test_a_merge_can_also_correct_the_targets_title_and_type(self, given_bundle: FlowBundle):
        # GIVEN two experiences that are the same job
        given_state = make_state(given_bundle, experiences=[
            make_experience("Helping out", "UNKNOWN"),
            make_experience("Helping at the shop", "UNKNOWN"),
        ])

        # WHEN one is merged into the other with a corrected title and type
        _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_1", merge_into_id="exp_0", title="Shop assistant", experience_type=WAGED))

        # THEN expect the surviving experience to carry the correction
        assert given_state.experiences[0].title == "Shop assistant"
        assert given_state.experiences[0].normalized_title == "shop assistant"
        assert given_state.experiences[0].experience_type == WAGED

    def test_returns_an_error_for_an_experience_id_that_does_not_exist(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience the Extractor made up is updated
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_99", title="Selling tomatoes"))

        # THEN expect the call to be refused
        assert actual_result.ok is False
        assert "exp_99" in actual_result.error

    def test_returns_an_error_for_a_merge_target_that_does_not_exist(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN it is merged into an id that is not in the ledger
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", merge_into_id="exp_99"))

        # THEN expect the call to be refused and the experience kept
        assert actual_result.ok is False
        assert "exp_99" in actual_result.error
        assert len(given_state.experiences) == 1

    def test_returns_an_error_when_an_experience_is_merged_into_itself(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN it is merged into itself
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", merge_into_id="exp_0"))

        # THEN expect the call to be refused and the experience kept
        assert actual_result.ok is False
        assert len(given_state.experiences) == 1

    def test_returns_an_error_for_a_type_that_is_not_in_the_catalog(self, given_bundle: FlowBundle):
        # GIVEN a ledger with one experience
        given_state = make_state(given_bundle, experiences=[make_experience("Selling tomatoes", SELF)])

        # WHEN its type is changed to one the catalog does not declare
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", experience_type="MADE_UP_TYPE"))

        # THEN expect the call to be refused and the type left alone
        assert actual_result.ok is False
        assert "MADE_UP_TYPE" in actual_result.error
        assert given_state.experiences[0].experience_type == SELF

    def test_can_set_the_type_back_to_unknown(self, given_bundle: FlowBundle):
        # GIVEN a ledger with a typed experience
        given_state = make_state(given_bundle, experiences=[make_experience("Helping at the farm", UNPAID)])

        # WHEN a later answer makes the type doubtful again
        actual_result = _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", experience_type="UNKNOWN"))

        # THEN expect the reserved UNKNOWN type to be accepted
        assert actual_result.ok is True
        assert given_state.experiences[0].experience_type == "UNKNOWN"
