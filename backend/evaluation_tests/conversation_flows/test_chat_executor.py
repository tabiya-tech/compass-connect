# pylint: disable=missing-function-docstring  # test names describe each test
"""Deterministic unit tests for background skill linking in the evaluation chat executor."""
import logging
from unittest.mock import Mock

import pytest

from app.agent.explore_experiences_agent_director import DiveInPhase
from app.application_state import ApplicationState
from app.conversation_flows._test_agent_doubles import FakeSkillLinker
from app.conversation_flows.projection import project_to_explore_state
from app.conversation_flows.stages._test_fixtures import WAGED, make_bundle, make_experience, make_state
from app.countries import Country
from evaluation_tests.conversation_flows.chat_executor import (
    _link_pending_skills_after_conversation,  # pylint: disable=protected-access
)

SESSION_ID = 42
WASHING_CARS = "Washing cars at a garage"
SELLING_TOMATOES = "Selling tomatoes at the market"


def _make_flow_app_state(*, status: str = "PENDING", titles: tuple[str, ...] = (WASHING_CARS,)) -> ApplicationState:
    app_state = ApplicationState.new_state(SESSION_ID)
    app_state.explore_experiences_director_state.country_of_user = Country.KENYA
    experiences = [make_experience(title, WAGED, status="COMPLETE") for title in titles]
    for experience in experiences:
        experience.skill_linking_status = status
    flow_state = make_state(
        make_bundle(),
        session_id=SESSION_ID,
        experiences=experiences,
    )
    app_state.conversation_flow_state = flow_state
    project_to_explore_state(flow_state, app_state.explore_experiences_director_state)
    return app_state


class TestLinkPendingSkillsAfterConversation:
    """Tests for linking pending background skills after a live evaluation conversation ends."""

    @pytest.mark.asyncio
    async def test_links_pending_experiences_into_flow_and_explore_states(self):
        # GIVEN a finished conversation state with one experience still PENDING background linking
        given_state = _make_flow_app_state(status="PENDING")
        given_uuid = given_state.conversation_flow_state.experiences[0].uuid
        given_linker = FakeSkillLinker()

        # WHEN post-conversation linking runs
        actual_state = await _link_pending_skills_after_conversation(
            given_state,
            skill_linker_factory=lambda: given_linker,
        )

        # THEN expect the linker to have been called for the user's country
        assert [call.experience_title for call in given_linker.calls] == [WASHING_CARS]
        assert given_linker.calls[0].country_of_interest == Country.KENYA

        # AND expect flow_state to hold the linked skills and status
        actual_flow_exp = actual_state.conversation_flow_state.experiences[0]
        assert actual_flow_exp.skill_linking_status == "LINKED"
        assert [skill.preferredLabel for skill in actual_flow_exp.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]

        # AND expect explore_experiences_director_state to be synced to PROCESSED with the linked skills
        actual_exp_state = actual_state.explore_experiences_director_state.experiences_state[given_uuid]
        assert actual_exp_state.dive_in_phase == DiveInPhase.PROCESSED
        assert [skill.preferredLabel for skill in actual_exp_state.experience.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]
        assert len(actual_state.explore_experiences_director_state.explored_experiences) == 1
        assert [
            skill.preferredLabel
            for _, skill in actual_state.explore_experiences_director_state.explored_experiences[0].top_skills
        ] == [f"top skill of {WASHING_CARS}"]

    @pytest.mark.asyncio
    async def test_logs_warning_and_still_links_siblings_when_an_experience_fails(self, caplog):
        # GIVEN two PENDING experiences where linking fails for the first and succeeds for the second
        given_state = _make_flow_app_state(status="PENDING", titles=(WASHING_CARS, SELLING_TOMATOES))
        given_failed_uuid = given_state.conversation_flow_state.experiences[0].uuid
        given_succeeded_uuid = given_state.conversation_flow_state.experiences[1].uuid
        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN post-conversation linking runs
        with caplog.at_level(logging.WARNING, logger="evaluation_tests.conversation_flows.chat_executor"):
            actual_state = await _link_pending_skills_after_conversation(
                given_state,
                skill_linker_factory=lambda: given_linker,
            )

        # THEN expect a warning mentioning the failed UUID without raising
        assert any(
            record.levelno == logging.WARNING and given_failed_uuid in record.getMessage()
            for record in caplog.records
        )

        # AND expect the failed experience to remain PENDING / LINKING_RANKING
        actual_flow_by_uuid = {exp.uuid: exp for exp in actual_state.conversation_flow_state.experiences}
        assert actual_flow_by_uuid[given_failed_uuid].skill_linking_status == "PENDING"
        assert (
            actual_state.explore_experiences_director_state.experiences_state[given_failed_uuid].dive_in_phase
            == DiveInPhase.LINKING_RANKING
        )

        # AND expect the sibling experience to be linked and synced to PROCESSED
        assert actual_flow_by_uuid[given_succeeded_uuid].skill_linking_status == "LINKED"
        assert (
            actual_state.explore_experiences_director_state.experiences_state[given_succeeded_uuid].dive_in_phase
            == DiveInPhase.PROCESSED
        )
        assert [
            skill.preferredLabel
            for _, skill in actual_state.explore_experiences_director_state.explored_experiences[0].top_skills
        ] == [f"top skill of {SELLING_TOMATOES}"]

    @pytest.mark.asyncio
    async def test_returns_state_unchanged_when_no_pending_experiences_exist(self):
        # GIVEN a finished conversation state with no pending experiences
        given_state = _make_flow_app_state(status="LINKED")
        given_factory = Mock(side_effect=AssertionError("skill_linker_factory must not be called"))

        # WHEN post-conversation linking runs
        actual_state = await _link_pending_skills_after_conversation(
            given_state,
            skill_linker_factory=given_factory,
        )

        # THEN expect the factory not to be called and the same state to be returned
        given_factory.assert_not_called()
        assert actual_state is given_state

    @pytest.mark.asyncio
    async def test_returns_state_unchanged_when_conversation_flow_state_is_none(self):
        # GIVEN a legacy session with no conversation_flow_state
        given_state = ApplicationState.new_state(SESSION_ID)
        given_factory = Mock(side_effect=AssertionError("skill_linker_factory must not be called"))

        # WHEN post-conversation linking runs
        actual_state = await _link_pending_skills_after_conversation(
            given_state,
            skill_linker_factory=given_factory,
        )

        # THEN expect the factory not to be called and the same state to be returned
        given_factory.assert_not_called()
        assert actual_state is given_state
