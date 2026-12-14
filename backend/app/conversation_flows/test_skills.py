# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the ``link_skills`` milestone: linking the harness's experiences through ``ISkillLinker``."""
import asyncio

import pytest

from app.agent.experience.work_type import WorkType
from app.conversation_flows._test_harness_doubles import FakeSkillLinker
from app.conversation_flows.skills import link_experiences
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
