# pylint: disable=missing-function-docstring  # test names describe each test
import pytest

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.stages._test_fixtures import make_bundle, make_experience, make_state
from app.conversation_flows.state import (
    AddExperienceCall,
    CurrentTarget,
    ConversationFlowState,
    UpdateExperienceCall,
)
from app.conversation_flows.tools.experiences import (
    add_experience,
    normalize_title,
    update_experience,
)

WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
SELF = "SELF_EMPLOYMENT"
UNPAID = "UNSEEN_UNPAID"


@pytest.fixture(name="given_bundle", scope="module")
def _given_bundle() -> FlowBundle:
    return make_bundle()


def _call(state: ConversationFlowState, bundle: FlowBundle, call):
    """Run one tool call with the bundle's pinned types and flow."""
    handlers = {
        AddExperienceCall: add_experience,
        UpdateExperienceCall: update_experience,
    }
    return handlers[type(call)](state, call, types=bundle.experience_types.config, flow=bundle.flow.config)


class TestNormalizeTitle:
    """Tests for the title key the merge check compares on."""

    @pytest.mark.parametrize("given_title, expected", [
        ("Selling tomatoes", "selling tomatoes"),
        ("  Selling   TOMATOES  ", "selling tomatoes"),
        ("Selling tomatoes.", "selling tomatoes"),
        ("Shop assistant (part-time)", "shop assistant part-time"),
        ("Selling tomatoes, onions", "selling tomatoes onions"),
        ("C++ developer", "c++ developer"),
        ("C# developer", "c# developer"),
        ("", ""),
        ("!!!", ""),
    ], ids=["plain", "whitespace", "trailing-punctuation", "brackets-keep-hyphen", "comma",
            "c-plus-plus", "c-sharp", "empty", "punctuation-only"])
    def test_lowercases_trims_and_strips_the_punctuation_around_words(self, given_title: str, expected: str):
        # GIVEN a title as the Extractor wrote it
        # WHEN it is normalized
        actual = normalize_title(given_title)

        # THEN expect a lowercase, single-spaced key that keeps the punctuation inside words
        assert actual == expected


class TestAddExperience:
    """Tests for recording a new experience."""

    def test_creates_an_experience_under_the_topic_just_asked_with_a_new_id(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger while the interview is asking the second topic
        given_state = make_state(given_bundle, active_topic_index=1,
                                 current_target=CurrentTarget(kind="topic", id="own_account"))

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

    @pytest.mark.parametrize("given_target", [
        None,
        CurrentTarget(kind="breadth"),
        CurrentTarget(kind="closing"),
    ], ids=["broad-opener", "breadth-question", "closing"])
    def test_records_no_topic_when_the_question_named_none(self, given_bundle: FlowBundle,
                                                          given_target: CurrentTarget | None):
        # GIVEN a question that asked about no topic in particular, while the first topic is the active one
        given_state = make_state(given_bundle, active_topic_index=0, current_target=given_target)

        # WHEN an experience is reported in the answer
        _call(given_state, given_bundle, AddExperienceCall(title="Selling tomatoes", experience_type=SELF))

        # THEN expect the experience to belong to no topic, rather than to the first one
        assert given_state.experiences[0].reported_under_topic_id is None

    def test_records_the_topic_of_a_follow_up_question(self, given_bundle: FlowBundle):
        # GIVEN the "anything else?" follow-up for the unpaid topic
        given_state = make_state(given_bundle, current_target=CurrentTarget(kind="topic_follow_up", id="unpaid"))

        # WHEN an experience is reported in the answer
        _call(given_state, given_bundle, AddExperienceCall(title="Caring for my brother", experience_type=UNPAID))

        # THEN expect it to belong to the unpaid topic
        assert given_state.experiences[0].reported_under_topic_id == "unpaid"

    def test_records_the_topic_of_the_experience_a_depth_question_was_about(self, given_bundle: FlowBundle):
        # GIVEN a depth question about an experience reported under the own-account topic
        given_state = make_state(given_bundle, experiences=[
            make_experience("Selling tomatoes", SELF, reported_under_topic_id="own_account")],
            current_target=CurrentTarget(kind="experience", id="exp_0"))

        # WHEN another experience comes up in the answer
        _call(given_state, given_bundle, AddExperienceCall(title="Selling onions at night", experience_type=SELF))

        # THEN expect it to belong to the same topic
        assert given_state.experiences[1].reported_under_topic_id == "own_account"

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


    def test_records_the_company_location_and_timeline_the_person_gave(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience is reported with where and when it took place
        _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF,
            company=" Mama Njeri's kiosk ", location="Kisumu", timeline="2019 to 2021"))

        # THEN expect all three to be recorded
        actual_experience = given_state.experiences[0]
        assert actual_experience.company == "Mama Njeri's kiosk"
        assert actual_experience.location == "Kisumu"
        assert actual_experience.timeline == "2019 to 2021"

    def test_records_no_details_the_person_did_not_give(self, given_bundle: FlowBundle):
        # GIVEN an empty ledger
        given_state = make_state(given_bundle)

        # WHEN an experience is reported with a blank company and no location or timeline
        _call(given_state, given_bundle, AddExperienceCall(title="Selling tomatoes", experience_type=SELF, company=" "))

        # THEN expect none of them to be recorded
        actual_experience = given_state.experiences[0]
        assert (actual_experience.company, actual_experience.location, actual_experience.timeline) == (None, None, None)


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


    def test_titles_that_differ_only_in_meaningful_punctuation_are_not_merged(self, given_bundle: FlowBundle):
        # GIVEN a C++ developer job in the ledger
        given_state = make_state(given_bundle, experiences=[make_experience("C++ developer", WAGED)])

        # WHEN a C# developer job of the same type is reported
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="C# developer", experience_type=WAGED, responsibilities=["I build C# apps"]))

        # THEN expect a new experience, and the C++ one left alone
        assert actual_result.experience_id == "exp_1"
        assert given_state.experiences[0].responsibilities == []

    def test_an_exact_title_match_wins_over_an_earlier_subset_match(self, given_bundle: FlowBundle):
        # GIVEN a "Driver" job and, later in the ledger, a "School bus driver" job of the same type
        given_state = make_state(given_bundle, experiences=[
            make_experience("Driver", WAGED),
            make_experience("School bus driver", WAGED),
        ])

        # WHEN the school bus job is reported again with a new responsibility
        actual_result = _call(given_state, given_bundle, AddExperienceCall(
            title="School bus driver", experience_type=WAGED, responsibilities=["I check the tyres"]))

        # THEN expect it to land on the school bus job, not on the earlier "Driver"
        assert actual_result.experience_id == "exp_1"
        assert given_state.experiences[0].responsibilities == []
        assert given_state.experiences[1].responsibilities == ["I check the tyres"]

    def test_a_merge_adds_the_details_that_were_missing_and_keeps_the_recorded_ones(self, given_bundle: FlowBundle):
        # GIVEN a ledger with an experience whose location is known
        given_experience = make_experience("Selling tomatoes", SELF)
        given_experience.location = "Kisumu"
        given_state = make_state(given_bundle, experiences=[given_experience])

        # WHEN the same job is reported again with another location and a timeline
        _call(given_state, given_bundle, AddExperienceCall(
            title="Selling tomatoes", experience_type=SELF, location="Nakuru", timeline="last year"))

        # THEN expect the timeline to be added and the location left alone
        assert given_state.experiences[0].location == "Kisumu"
        assert given_state.experiences[0].timeline == "last year"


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
        assert actual_experience.normalized_title == "helping at my uncle's shop"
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

    def test_adds_and_corrects_the_details_it_is_given_and_keeps_the_others(self, given_bundle: FlowBundle):
        # GIVEN an experience whose company and timeline are known
        given_experience = make_experience("Washing cars", WAGED)
        given_experience.company = "City Garage"
        given_experience.timeline = "2019 to 2021"
        given_state = make_state(given_bundle, experiences=[given_experience])

        # WHEN a later answer corrects the company and gives the location
        _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_0", company="Shine Garage", location="Nakuru"))

        # THEN expect those two to be recorded, and the timeline and the title to stand
        actual_experience = given_state.experiences[0]
        assert actual_experience.company == "Shine Garage"
        assert actual_experience.location == "Nakuru"
        assert actual_experience.timeline == "2019 to 2021"
        assert actual_experience.title == "Washing cars"

    def test_a_merge_takes_over_the_details_the_target_does_not_have(self, given_bundle: FlowBundle):
        # GIVEN two experiences that are the same job, each with its own details
        given_target = make_experience("Selling at the market", SELF)
        given_target.location = "Kisumu"
        given_source = make_experience("Market stall", SELF)
        given_source.location = "Nakuru"
        given_source.timeline = "2019 to 2021"
        given_state = make_state(given_bundle, experiences=[given_target, given_source])

        # WHEN the second is merged into the first by a call that names the company
        _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_1", merge_into_id="exp_0", company="Mama Njeri's stall"))

        # THEN expect the target's location to stand, with the source's timeline and the call's company added
        actual_experience = given_state.experiences[0]
        assert actual_experience.location == "Kisumu"
        assert actual_experience.timeline == "2019 to 2021"
        assert actual_experience.company == "Mama Njeri's stall"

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

    def test_a_merge_into_an_unknown_experience_keeps_the_sources_known_type(self, given_bundle: FlowBundle):
        # GIVEN an UNKNOWN experience and a self-employment experience that are the same work
        given_state = make_state(given_bundle, experiences=[
            make_experience("Helping at the stall", "UNKNOWN"),
            make_experience("Selling at the stall", SELF),
        ])

        # WHEN the typed one is merged into the UNKNOWN one, without a type override
        _call(given_state, given_bundle, UpdateExperienceCall(experience_id="exp_1", merge_into_id="exp_0"))

        # THEN expect the surviving experience to keep the known type
        assert given_state.experiences[0].experience_type == SELF

    @pytest.mark.parametrize("given_override", [WAGED, "UNKNOWN"])
    def test_a_merge_honours_an_explicit_type_override(self, given_bundle: FlowBundle, given_override: str):
        # GIVEN an UNKNOWN experience and a self-employment experience that are the same work
        given_state = make_state(given_bundle, experiences=[
            make_experience("Helping at the stall", "UNKNOWN"),
            make_experience("Selling at the stall", SELF),
        ])

        # WHEN the typed one is merged into the UNKNOWN one with an explicit type
        _call(given_state, given_bundle, UpdateExperienceCall(
            experience_id="exp_1", merge_into_id="exp_0", experience_type=given_override))

        # THEN expect the explicit type, even when it is UNKNOWN
        assert given_state.experiences[0].experience_type == given_override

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
