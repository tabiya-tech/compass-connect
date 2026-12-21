# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the ``link_skills`` milestone: linking the harness's experiences through ``ISkillLinker``."""
import asyncio
from datetime import datetime, timezone

import pytest

from app.agent.experience.work_type import WorkType
from app.conversation_flows._test_harness_doubles import FakeLinkedSkillsRepository, FakeSkillLinker, a_skill
from app.conversation_flows.linked_skills_repository import LinkedSkills
from app.conversation_flows.skills import LINK_CLAIM_TIMEOUT, link_experiences, link_for_frontend, \
    merge_linked_skills
from app.conversation_flows.stages._test_fixtures import SELF, UNPAID, WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.state import HarnessSessionState
from app.countries import Country

WASHING_CARS = "Washing cars at a garage"
SELLING_TOMATOES = "Selling tomatoes at the market"
CARING_FOR_A_RELATIVE = "Caring for my grandmother"


def _given_state_with(*experiences) -> HarnessSessionState:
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


def _given_linked(state: HarnessSessionState, experience_id: str, title: str) -> LinkedSkills:
    experience = state.find_experience(experience_id)
    return LinkedSkills(session_id=state.session_id, experience_id=experience_id,
                        experience_uuid=experience.uuid if experience is not None else None, status="done",
                        started_at=datetime.now(timezone.utc),
                        top_skills=[a_skill(f"top skill of {title}")],
                        remaining_skills=[a_skill(f"other skill of {title}")],
                        normalized_title=f"Normalized {title}")


class TestMergeLinkedSkills:
    """Tests for taking the skills the frontend's link request found into the state."""

    def test_the_skills_found_are_written_into_their_experience(self):
        # GIVEN a session whose last turn left one experience to the frontend
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences_awaiting_skills = ["exp_0"]
        # AND the skills the link request found for it
        given_linked = _given_linked(given_state, "exp_0", WASHING_CARS)

        # WHEN they are merged
        actual_merged = merge_linked_skills(given_state, [given_linked])

        # THEN expect the experience to have them, and to be linked
        actual_experience = given_state.experiences[0]
        assert actual_experience.top_skills == given_linked.top_skills
        assert actual_experience.remaining_skills == given_linked.remaining_skills
        assert actual_experience.normalized_title == given_linked.normalized_title
        assert actual_experience.skills_linked is True
        # AND expect it to no longer wait for the frontend
        assert not given_state.experiences_awaiting_skills
        # AND expect the row to be reported as merged, so it can be deleted
        assert actual_merged == [given_linked.experience_id]

    def test_an_experience_linked_since_keeps_its_skills(self):
        # GIVEN an experience the closing turn has linked already
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED, skills_linked=True))
        given_state.experiences[0].top_skills = [a_skill("the closing turn's skill")]
        given_top_skills = list(given_state.experiences[0].top_skills)
        # AND skills the link request found for it as well
        given_linked = _given_linked(given_state, "exp_0", WASHING_CARS)

        # WHEN they are merged
        actual_merged = merge_linked_skills(given_state, [given_linked])

        # THEN expect the experience to keep the skills it has
        assert given_state.experiences[0].top_skills == given_top_skills
        # AND expect the row to be reported all the same, so it does not linger
        assert actual_merged == [given_linked.experience_id]

    def test_the_skills_of_an_experience_that_no_longer_exists_are_dropped(self):
        # GIVEN a session with one experience
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        # AND skills found for an experience that was merged away since
        given_linked = _given_linked(given_state, "exp_7", SELLING_TOMATOES)

        # WHEN they are merged
        actual_merged = merge_linked_skills(given_state, [given_linked])

        # THEN expect the experience that is there to be untouched
        assert given_state.experiences[0].skills_linked is False
        # AND expect the row to be reported, so it does not linger
        assert actual_merged == [given_linked.experience_id]


    def test_skills_found_before_the_session_was_reset_are_dropped(self):
        # GIVEN skills a link request found for the session's first experience
        given_old_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_linked = _given_linked(given_old_state, "exp_0", WASHING_CARS)
        # AND the session was reset since, so its new first experience has the same ID
        given_new_state = _given_state_with(make_experience(SELLING_TOMATOES, SELF))
        assert given_new_state.experiences[0].experience_id == given_linked.experience_id

        # WHEN they are merged into the reset session
        actual_merged = merge_linked_skills(given_new_state, [given_linked])

        # THEN expect the new experience not to get the old one's skills
        assert given_new_state.experiences[0].skills_linked is False
        assert not given_new_state.experiences[0].top_skills
        # AND expect the row to be reported, so it is deleted
        assert actual_merged == [given_linked.experience_id]


class TestLinkForFrontend:
    """Tests for the frontend's link request, which links what the last turn left and saves it apart from the state."""

    @pytest.mark.asyncio
    async def test_the_experiences_left_to_the_frontend_are_linked_and_saved_apart_from_the_state(self):
        # GIVEN a session whose last turn left two experiences to the frontend
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences_awaiting_skills = ["exp_0", "exp_1"]
        given_repository = FakeLinkedSkillsRepository()
        given_linker = FakeSkillLinker(hold=asyncio.Event(), expected_calls=2)

        # WHEN the frontend asks for them to be linked
        await link_for_frontend(given_state, repository=given_repository, skill_linker=given_linker,
                                country_of_user=Country.KENYA)

        # THEN expect both to have been linked at the same time
        assert given_linker.max_in_flight == 2
        # AND expect their skills to have been saved for the next reader of the state
        actual_linked = {row.experience_id: row for row in await given_repository.find_linked(given_state.session_id)}
        assert sorted(actual_linked) == ["exp_0", "exp_1"]
        assert [skill.preferredLabel for skill in actual_linked["exp_0"].top_skills] == [
            f"top skill of {WASHING_CARS}"]
        assert actual_linked["exp_0"].normalized_title == f"Normalized {WASHING_CARS}"
        # AND expect each to name the experience it was found for, so a reset session cannot take them
        assert actual_linked["exp_0"].experience_uuid == given_state.experiences[0].uuid
        # AND expect the state itself to be untouched, since a turn may be saving it at the same time
        assert [experience.skills_linked for experience in given_state.experiences] == [False, False]

    @pytest.mark.asyncio
    async def test_an_experience_another_request_is_linking_is_skipped(self):
        # GIVEN an experience left to the frontend
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences_awaiting_skills = ["exp_0"]
        # AND another request that started linking it a moment ago
        given_repository = FakeLinkedSkillsRepository([LinkedSkills(
            session_id=given_state.session_id, experience_id="exp_0", status="linking",
            started_at=datetime.now(timezone.utc))])
        given_linker = FakeSkillLinker()

        # WHEN the frontend asks for it to be linked again
        await link_for_frontend(given_state, repository=given_repository, skill_linker=given_linker,
                                country_of_user=Country.KENYA)

        # THEN expect it not to be linked twice
        assert not given_linker.calls

    @pytest.mark.asyncio
    async def test_an_experience_whose_request_died_is_linked_again(self):
        # GIVEN an experience left to the frontend
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences_awaiting_skills = ["exp_0"]
        # AND a request that started linking it too long ago to still be running
        given_repository = FakeLinkedSkillsRepository([LinkedSkills(
            session_id=given_state.session_id, experience_id="exp_0", status="linking",
            started_at=datetime.now(timezone.utc) - LINK_CLAIM_TIMEOUT * 2)])
        given_linker = FakeSkillLinker()

        # WHEN the frontend asks for it to be linked
        await link_for_frontend(given_state, repository=given_repository, skill_linker=given_linker,
                                country_of_user=Country.KENYA)

        # THEN expect it to have been linked
        assert [call.experience_title for call in given_linker.calls] == [WASHING_CARS]
        assert len(await given_repository.find_linked(given_state.session_id)) == 1

    @pytest.mark.asyncio
    async def test_an_experience_linked_already_is_skipped(self):
        # GIVEN an experience left to the frontend that is linked already
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED, skills_linked=True))
        given_state.experiences_awaiting_skills = ["exp_0"]
        given_linker = FakeSkillLinker()

        # WHEN the frontend asks for it to be linked
        await link_for_frontend(given_state, repository=FakeLinkedSkillsRepository(), skill_linker=given_linker,
                                country_of_user=Country.KENYA)

        # THEN expect no call
        assert not given_linker.calls

    @pytest.mark.asyncio
    async def test_an_experience_whose_linking_fails_is_released_and_the_others_saved(self):
        # GIVEN two experiences left to the frontend
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences_awaiting_skills = ["exp_0", "exp_1"]
        given_repository = FakeLinkedSkillsRepository()
        # AND a linker that fails on the first one
        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN the frontend asks for them to be linked
        await link_for_frontend(given_state, repository=given_repository, skill_linker=given_linker,
                                country_of_user=Country.KENYA)

        # THEN expect the other one to be saved
        assert [row.experience_id for row in await given_repository.find_linked(given_state.session_id)] == ["exp_1"]
        # AND expect the failed one to hold no claim, so the next request can link it
        assert (given_state.session_id, "exp_0") not in given_repository.rows
