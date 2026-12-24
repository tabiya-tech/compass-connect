# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the ``link_skills`` milestone: linking the harness's experiences through ``ISkillLinker``."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.agent.experience.work_type import WorkType
from app.application_state import StateUpdate
from app.conversation_flows._test_agent_doubles import FakeSkillLinker
from app.conversation_flows.skills import link_experiences, link_pending_experiences
from app.conversation_flows.stages._test_fixtures import SELF, UNPAID, WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.state import LINKING_LEASE_SECONDS, ConversationFlowState
from app.countries import Country
from app.server_dependencies.database_collections import Collections

WASHING_CARS = "Washing cars at a garage"
SELLING_TOMATOES = "Selling tomatoes at the market"
CARING_FOR_A_RELATIVE = "Caring for my grandmother"


def _given_state_with(*experiences) -> ConversationFlowState:
    return make_state(make_bundle(), experiences=list(experiences))


class TestLinkExperiences:
    """Tests for linking a batch of experiences."""

    @pytest.mark.asyncio
    async def test_links_every_experience_and_saves_what_came_back(self):
        # GIVEN a session with one experience the person described
        given_state = _given_state_with(
            make_experience(WASHING_CARS, WAGED, responsibilities=["I cleaned the seats"]))
        given_state.experiences[0].questions_and_answers = [("What work have you done?", "I washed cars")]
        given_linker = FakeSkillLinker()

        # WHEN it is linked
        actual_stats = await link_experiences(given_state, ["exp_0"],
                                              skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect its skills, its normalized title and the stats of the call to come back
        actual_experience = given_state.experiences[0]
        assert [skill.preferredLabel for skill in actual_experience.top_skills] == [f"top skill of {WASHING_CARS}"]
        assert [skill.preferredLabel for skill in actual_experience.remaining_skills] == [
            f"other skill of {WASHING_CARS}"]
        assert actual_experience.normalized_title == f"Normalized {WASHING_CARS}"
        assert actual_experience.skills_linked is True
        assert len(actual_stats) == 1

        # AND expect the linker to have been told everything it needs about the experience
        assert given_linker.calls[0].experience_title == WASHING_CARS
        assert given_linker.calls[0].responsibilities == ["I cleaned the seats"]
        assert given_linker.calls[0].work_type == WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT
        assert given_linker.calls[0].country_of_interest == Country.KENYA
        assert given_linker.calls[0].questions_and_answers == [("What work have you done?", "I washed cars")]

    @pytest.mark.asyncio
    async def test_links_the_experiences_of_one_batch_at_the_same_time(self):
        # GIVEN a session with three experiences to link
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF),
                                        make_experience(CARING_FOR_A_RELATIVE, UNPAID))
        # AND a linker that only answers once all three calls have reached it
        given_linker = FakeSkillLinker(hold=asyncio.Event(), expected_calls=3)

        # WHEN they are linked together
        await link_experiences(given_state, ["exp_0", "exp_1", "exp_2"],
                               skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect all three to have been in flight at once, and all three to be linked
        assert given_linker.max_in_flight == 3
        assert [experience.skills_linked for experience in given_state.experiences] == [True, True, True]

    @pytest.mark.asyncio
    async def test_an_experience_whose_type_the_backend_has_no_equal_for_is_linked_without_a_work_type(self):
        # GIVEN a session with an experience whose type is not known yet
        given_state = _given_state_with(make_experience("Helping at my uncle's shop", "UNKNOWN"))
        given_linker = FakeSkillLinker()

        # WHEN it is linked
        await link_experiences(given_state, ["exp_0"], skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect the linker to have been told there is no work type, rather than a made-up one
        assert given_linker.calls[0].work_type is None
        assert given_state.experiences[0].skills_linked is True

    @pytest.mark.asyncio
    async def test_an_experience_with_no_responsibilities_is_still_linked(self):
        # GIVEN a session with an experience the person only named
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_linker = FakeSkillLinker()

        # WHEN it is linked
        await link_experiences(given_state, ["exp_0"], skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect it to have been linked from its title alone
        assert given_linker.calls[0].responsibilities == []
        assert given_state.experiences[0].skills_linked is True

    @pytest.mark.asyncio
    async def test_one_experience_that_fails_leaves_the_others_linked(self):
        # GIVEN a session with two experiences
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        # AND a linker that fails on the first one
        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN they are linked together
        await link_experiences(given_state, ["exp_0", "exp_1"],
                               skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect the other one to be linked, and the failed one to be left for a later turn
        assert given_state.experiences[0].skills_linked is False
        assert not given_state.experiences[0].top_skills
        assert given_state.experiences[1].skills_linked is True

    @pytest.mark.asyncio
    async def test_an_experience_that_no_longer_exists_is_skipped(self):
        # GIVEN a session with one experience
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_linker = FakeSkillLinker()

        # WHEN an experience that was merged away is linked along with it
        await link_experiences(given_state, ["exp_0", "exp_7"],
                               skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect only the one that is still there to have been linked
        assert len(given_linker.calls) == 1
        assert given_state.experiences[0].skills_linked is True

    @pytest.mark.asyncio
    async def test_nothing_to_link_calls_nothing(self):
        # GIVEN a session with an experience
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_linker = FakeSkillLinker()

        # WHEN the planner names no experience to link
        actual_stats = await link_experiences(given_state, [],
                                              skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect no call at all
        assert not given_linker.calls
        assert actual_stats == []


class _UpdateRecorder:
    """Test helper capturing ``update_state`` calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[int, list[StateUpdate]]] = []

    async def __call__(self, session_id: int, updates: list[StateUpdate]) -> None:
        self.calls.append((session_id, updates))

    @property
    def all_updates(self) -> list[StateUpdate]:
        return [update for _, updates in self.calls for update in updates]


class TestLinkPendingExperiences:
    """Tests for background linking, which persists each linked experience via targeted update_state calls."""

    @pytest.mark.asyncio
    async def test_pending_experiences_are_linked_and_persisted_via_update_state(self):
        # GIVEN a session whose last turn marked two experiences PENDING for background linking
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[1].skill_linking_status = "PENDING"
        given_recorder = _UpdateRecorder()
        given_linker = FakeSkillLinker(hold=asyncio.Event(), expected_calls=2)

        # WHEN pending experiences are linked in the background
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA)

        # THEN expect both to have been linked concurrently
        assert given_linker.max_in_flight == 2
        # AND expect a claim update followed by a linked-skills update for each experience
        exp0_uuid = given_state.experiences[0].uuid
        exp1_uuid = given_state.experiences[1].uuid
        linked_updates = [
            update for update in given_recorder.all_updates
            if any(key.endswith(".skill_linking_status") for key in update.set_fields)
        ]
        claim_updates = [
            update for update in given_recorder.all_updates
            if any(key.endswith(".linking_started_at") for key in update.set_fields)
            and not any(key.endswith(".skill_linking_status") for key in update.set_fields)
        ]
        assert len(claim_updates) == 2
        assert len(linked_updates) == 2
        updates_by_filter = {
            next(iter(update.filter_conditions)): update
            for update in linked_updates
        }
        assert f"experiences.{exp0_uuid}" in updates_by_filter
        assert f"experiences.{exp1_uuid}" in updates_by_filter
        exp0_update = updates_by_filter[f"experiences.{exp0_uuid}"]
        assert exp0_update.collection == Collections.CONVERSATION_FLOW_STATE
        assert exp0_update.set_fields[f"experiences.{exp0_uuid}.skill_linking_status"] == "LINKED"
        assert exp0_update.set_fields[f"experiences.{exp0_uuid}.linking_started_at"] is None
        assert exp0_update.set_fields[f"experiences.{exp0_uuid}.normalized_title"] == f"Normalized {WASHING_CARS}"
        assert [s["preferredLabel"] for s in exp0_update.set_fields[f"experiences.{exp0_uuid}.top_skills"]] == [
            f"top skill of {WASHING_CARS}"]
        # AND expect the in-memory state itself not to be mutated
        assert [experience.skills_linked for experience in given_state.experiences] == [False, False]

    @pytest.mark.asyncio
    async def test_skips_experience_with_active_linking_lease(self):
        # GIVEN one pending experience with an active lease and one without a lease
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[0].linking_started_at = given_now - timedelta(seconds=30)
        given_state.experiences[1].skill_linking_status = "PENDING"
        given_recorder = _UpdateRecorder()
        given_linker = FakeSkillLinker()

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA, now=given_now)

        # THEN expect only the unleased experience to be linked
        assert [call.experience_title for call in given_linker.calls] == [SELLING_TOMATOES]

    @pytest.mark.asyncio
    async def test_reclaims_experience_with_stale_linking_lease(self):
        # GIVEN a pending experience whose lease expired
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[0].linking_started_at = given_now - timedelta(seconds=LINKING_LEASE_SECONDS + 5)
        given_recorder = _UpdateRecorder()
        given_linker = FakeSkillLinker()

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA, now=given_now)

        # THEN expect it to be reclaimed and linked
        assert [call.experience_title for call in given_linker.calls] == [WASHING_CARS]

    @pytest.mark.asyncio
    async def test_filters_by_experience_id_or_uuid(self):
        # GIVEN two pending experiences
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[1].skill_linking_status = "PENDING"
        given_recorder = _UpdateRecorder()
        given_linker = FakeSkillLinker()

        # WHEN linking is requested for only exp_1 (by experience_id)
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA, experience_id="exp_1")

        # THEN expect only exp_1 to be linked
        assert [call.experience_title for call in given_linker.calls] == [SELLING_TOMATOES]

        # WHEN linking is requested for exp_0 by uuid
        given_linker_uuid = FakeSkillLinker()
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker_uuid,
                                       country_of_user=Country.KENYA, experience_id=given_state.experiences[0].uuid)

        # THEN expect only exp_0 to be linked
        assert [call.experience_title for call in given_linker_uuid.calls] == [WASHING_CARS]

    @pytest.mark.asyncio
    async def test_an_experience_linked_already_is_skipped(self):
        # GIVEN an experience that is already linked
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED, skills_linked=True))
        given_linker = FakeSkillLinker()
        given_recorder = _UpdateRecorder()

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA)

        # THEN expect no linker call and no state update
        assert not given_linker.calls
        assert not given_recorder.calls

    @pytest.mark.asyncio
    async def test_an_experience_whose_linking_fails_releases_its_lease_and_the_others_are_saved(self):
        # GIVEN two pending experiences, with the linker failing on the first
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[1].skill_linking_status = "PENDING"
        given_recorder = _UpdateRecorder()
        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=given_recorder, skill_linker=given_linker,
                                       country_of_user=Country.KENYA, now=given_now)

        # THEN expect the first experience to have released its lease (and not written skills)
        exp0_uuid = given_state.experiences[0].uuid
        exp1_uuid = given_state.experiences[1].uuid
        exp0_release_updates = [
            update for update in given_recorder.all_updates
            if update.set_fields.get(f"experiences.{exp0_uuid}.linking_started_at") is None
            and f"experiences.{exp0_uuid}.linking_started_at" in update.set_fields
            and f"experiences.{exp0_uuid}.skill_linking_status" not in update.set_fields
        ]
        assert len(exp0_release_updates) == 1
        assert exp0_release_updates[0].filter_conditions == {
            f"experiences.{exp0_uuid}": {"$exists": True},
            f"experiences.{exp0_uuid}.linking_started_at": {"$eq": given_now},
        }
        # AND expect the second experience to be persisted as LINKED
        linked_updates = [
            update for update in given_recorder.all_updates
            if update.set_fields.get(f"experiences.{exp1_uuid}.skill_linking_status") == "LINKED"
        ]
        assert len(linked_updates) == 1
        assert linked_updates[0].filter_conditions == {
            f"experiences.{exp1_uuid}": {"$exists": True},
            f"experiences.{exp1_uuid}.skill_linking_status": {"$ne": "LINKED"},
        }
