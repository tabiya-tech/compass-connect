# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the ``link_skills`` milestone: linking the harness's experiences through ``ISkillLinker``."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.agent_types import LLMStats
from app.agent.experience.work_type import WorkType
from app.agent.explore_experiences_agent_director import DiveInPhase
from app.agent.skill_linker.classifier import ClassifierApiVersion
from app.agent.skill_linker.classifier.client import ClassifierClient, ClassifierServiceError, ClassifierV2Response
from app.agent.skill_linker.classifier.linker import ClassifierSkillLinker
from app.agent.skill_linker.linker import SkillLinkerUnavailableError
from app.application_state import ApplicationState, StateUpdate
from app.conversation_flows._test_agent_doubles import FakeSkillLinker
from app.conversation_flows.projection import project_to_explore_state
from app.conversation_flows.skills import LinkPendingResult, link_experiences, link_pending_experiences
from app.conversation_flows.stages._test_fixtures import SELF, UNPAID, WAGED, make_bundle, make_experience, make_state
from app.conversation_flows.state import LINKING_LEASE_SECONDS, MAX_LINKING_ATTEMPTS, ConversationFlowState
from app.conversation_flows.state_updates import diff_flow_state
from app.countries import Country
from app.server_dependencies.database_collections import Collections
from app.store.in_memory_application_state_store import InMemoryApplicationStateStore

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
    async def test_an_unavailable_linker_leaves_the_experience_unlinked_but_keeps_its_llm_stats(self):
        # GIVEN a session with one experience and a linker that fails after making an LLM call
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_stats = [LLMStats(prompt_token_count=10, response_token_count=5, response_time_in_sec=0.2)]
        given_linker = MagicMock()
        given_linker.execute = AsyncMock(
            side_effect=SkillLinkerUnavailableError("classifier down", llm_stats=given_stats)
        )

        # WHEN it is linked
        actual_stats = await link_experiences(given_state, ["exp_0"],
                                              skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect the experience to stay unlinked while preserving the stats recorded before the failure
        assert given_state.experiences[0].skills_linked is False
        assert actual_stats == given_stats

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

    async def __call__(self, session_id: int, updates: list[StateUpdate]) -> list[bool]:
        self.calls.append((session_id, updates))
        return [True] * len(updates)

    @property
    def all_updates(self) -> list[StateUpdate]:
        return [update for _, updates in self.calls for update in updates]

    def claim_updates(self, exp_uuid: str | None = None) -> list[StateUpdate]:
        return [
            update for update in self.all_updates
            if self._matches_field(update, exp_uuid, "linking_started_at")
            and not self._matches_field(update, exp_uuid, "skill_linking_status")
            and all(v is not None for k, v in update.set_fields.items() if k.endswith(".linking_started_at"))
        ]

    def release_updates(self, exp_uuid: str | None = None) -> list[StateUpdate]:
        return [
            update for update in self.all_updates
            if self._matches_field(update, exp_uuid, "linking_started_at")
            and not self._matches_field(update, exp_uuid, "skill_linking_status")
            and any(v is None for k, v in update.set_fields.items() if k.endswith(".linking_started_at"))
        ]

    def linked_updates(self, exp_uuid: str | None = None) -> list[StateUpdate]:
        return [
            update for update in self.all_updates
            if self._matches_field(update, exp_uuid, "skill_linking_status")
        ]

    @staticmethod
    def _matches_field(update: StateUpdate, exp_uuid: str | None, field: str) -> bool:
        if exp_uuid is not None:
            return f"experiences.{exp_uuid}.{field}" in update.set_fields
        return any(key.endswith(f".{field}") for key in update.set_fields)


async def _given_store_with_pending_experience() -> tuple[InMemoryApplicationStateStore, int]:
    given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
    given_flow_state.experiences[0].skill_linking_status = "PENDING"
    given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
    given_app_state.conversation_flow_state = given_flow_state
    given_store = InMemoryApplicationStateStore()
    await given_store.save_state(given_app_state)
    return given_store, given_flow_state.session_id


async def _load_flow_state(store: InMemoryApplicationStateStore, session_id: int) -> ConversationFlowState:
    return (await store.get_state(session_id)).conversation_flow_state


class TestLinkingTimeoutAndAttempts:
    """Tests for what bounds background linking: how long one attempt runs, and how many there are."""

    @pytest.mark.asyncio
    async def test_a_linker_that_exceeds_the_timeout_fails_and_releases_its_lease(self, caplog):
        # GIVEN a pending experience and a linker that never answers
        given_store, given_session_id = await _given_store_with_pending_experience()
        given_linker = FakeSkillLinker(hold=asyncio.Event(), expected_calls=2)

        # WHEN it is linked with a short timeout
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=given_linker, country_of_user=Country.KENYA, linker_timeout_seconds=0.01)

        # THEN expect it to be reported as failed, with the lease released for the next request
        actual_experience = (await _load_flow_state(given_store, given_session_id)).experiences[0]
        assert actual_result == LinkPendingResult(failed_uuids=(actual_experience.uuid,))
        assert actual_experience.skill_linking_status == "PENDING"
        assert actual_experience.linking_started_at is None
        assert actual_experience.linking_attempts == 1
        # AND expect the log to say which attempt it was and why it failed
        assert "attempt 1 after 0.0s: TimeoutError()" in caplog.text

    @pytest.mark.asyncio
    async def test_logs_how_long_linking_took(self, caplog):
        # GIVEN a pending experience
        caplog.set_level("INFO")
        given_store, given_session_id = await _given_store_with_pending_experience()

        # WHEN it is linked
        await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=FakeSkillLinker(), country_of_user=Country.KENYA)

        # THEN expect the attempt to be logged when it starts, and its duration when it is done
        assert "attempt 1 (limit without a user retry: 3)." in caplog.text
        assert "1 top skills in background in 0.0s on attempt 1." in caplog.text

    @pytest.mark.asyncio
    async def test_stops_calling_the_linker_after_the_last_attempt_and_starts_over_when_the_inputs_change(self):
        # GIVEN a pending experience the linker always fails for
        given_store, given_session_id = await _given_store_with_pending_experience()
        given_failing_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN more requests than there are attempts try to link it
        for _ in range(MAX_LINKING_ATTEMPTS + 2):
            actual_result = await link_pending_experiences(
                await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
                skill_linker=given_failing_linker, country_of_user=Country.KENYA)
            # THEN expect every one of them to report it as failed
            assert len(actual_result.failed_uuids) == 1

        # AND expect the linker to have run only as often as allowed
        assert len(given_failing_linker.calls) == MAX_LINKING_ATTEMPTS

        # WHEN a turn changes the experience
        given_before = await _load_flow_state(given_store, given_session_id)
        given_after = given_before.snapshot()
        given_after.experiences[0].responsibilities.append("Waxing cars")
        await given_store.update_state(given_session_id, [diff_flow_state(given_before, given_after)])
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=FakeSkillLinker(), country_of_user=Country.KENYA)

        # THEN expect it to be linked
        assert len(actual_result.linked_uuids) == 1

    @pytest.mark.asyncio
    async def test_a_classifier_outage_is_a_failed_attempt_and_the_next_request_recovers(self):
        # GIVEN a pending experience and a classifier that cannot be reached
        given_store, given_session_id = await _given_store_with_pending_experience()
        given_client = MagicMock(spec=ClassifierClient)
        given_client.classify_v2 = AsyncMock(side_effect=ClassifierServiceError("unreachable"))
        given_linker = ClassifierSkillLinker(version=ClassifierApiVersion.V2, client=given_client)

        # WHEN it is linked
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect a failed attempt, and not an experience linked to no skills
        actual_experience = (await _load_flow_state(given_store, given_session_id)).experiences[0]
        assert actual_result == LinkPendingResult(failed_uuids=(actual_experience.uuid,))
        assert actual_experience.skill_linking_status == "PENDING"
        assert actual_experience.linking_started_at is None
        assert actual_experience.linking_attempts == 1

        # WHEN the classifier is back for the next request
        given_client.classify_v2 = AsyncMock(return_value=ClassifierV2Response.model_validate({"entities": [
            {"entity_type": "skill", "surface_form": "", "span": {"start": 0, "end": 1}, "matches": [
                {"entity_type": "skill", "similarity_score": 0.9,
                 "entity": {"uuid": "wash", "preferred_label": "wash vehicles"}}]}]}))
        await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect the experience to be linked to its skills
        actual_experience = (await _load_flow_state(given_store, given_session_id)).experiences[0]
        assert actual_experience.skill_linking_status == "LINKED"
        assert [skill.preferredLabel for skill in actual_experience.top_skills] == ["wash vehicles"]

    @pytest.mark.asyncio
    async def test_a_user_retry_links_an_experience_that_used_up_its_attempts(self):
        # GIVEN an experience that used up its attempts
        given_store, given_session_id = await _given_store_with_pending_experience()
        for _ in range(MAX_LINKING_ATTEMPTS):
            await link_pending_experiences(
                await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
                skill_linker=FakeSkillLinker(fails_for=(WASHING_CARS,)), country_of_user=Country.KENYA)

        # WHEN the user retries, and the linker still fails
        given_failing_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=given_failing_linker, country_of_user=Country.KENYA, retry_exhausted=True)

        # THEN expect one more attempt, which failed
        assert len(given_failing_linker.calls) == 1
        assert len(actual_result.failed_uuids) == 1

        # WHEN the user retries again, and the linker works
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=FakeSkillLinker(), country_of_user=Country.KENYA, retry_exhausted=True)

        # THEN expect the experience to be linked
        assert len(actual_result.linked_uuids) == 1
        assert (await _load_flow_state(given_store, given_session_id)).experiences[0].skill_linking_status == "LINKED"

    @pytest.mark.asyncio
    async def test_a_user_retry_does_not_start_a_second_attempt_while_one_is_running(self):
        # GIVEN an experience whose last attempt is still running
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[0].linking_attempts = MAX_LINKING_ATTEMPTS
        given_state.experiences[0].linking_started_at = given_now - timedelta(seconds=30)
        given_linker = FakeSkillLinker()

        # WHEN the user retries
        actual_result = await link_pending_experiences(
            given_state, update_state=_UpdateRecorder(), skill_linker=given_linker, country_of_user=Country.KENYA,
            now=given_now, retry_exhausted=True)

        # THEN expect it to be reported as in progress, without another attempt
        assert actual_result == LinkPendingResult(in_progress_uuids=(given_state.experiences[0].uuid,))
        assert not given_linker.calls

    @pytest.mark.asyncio
    async def test_attempts_that_kill_the_process_count(self):
        # GIVEN a pending experience
        given_store, given_session_id = await _given_store_with_pending_experience()
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)

        # AND every attempt ends without any cleanup, as when the process is killed
        for _ in range(MAX_LINKING_ATTEMPTS):
            given_linker = FakeSkillLinker(hold=asyncio.Event(), expected_calls=2)
            given_attempt = asyncio.create_task(link_pending_experiences(
                await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
                skill_linker=given_linker, country_of_user=Country.KENYA, now=given_now))
            while not given_linker.calls:
                await asyncio.sleep(0)
            given_attempt.cancel()
            with pytest.raises(asyncio.CancelledError):
                await given_attempt
            given_now += timedelta(seconds=LINKING_LEASE_SECONDS + 1)

        # WHEN the next request comes after the last lease expired
        given_next_linker = FakeSkillLinker()
        actual_result = await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=given_next_linker, country_of_user=Country.KENYA, now=given_now)

        # THEN expect it to be reported as failed without running the linker again
        assert len(actual_result.failed_uuids) == 1
        assert not given_next_linker.calls

    @pytest.mark.asyncio
    async def test_a_request_that_loaded_the_state_before_another_attempt_cannot_claim(self):
        # GIVEN a request that loaded the state before another one tried and failed
        given_store, given_session_id = await _given_store_with_pending_experience()
        given_stale_state = await _load_flow_state(given_store, given_session_id)
        await link_pending_experiences(
            await _load_flow_state(given_store, given_session_id), update_state=given_store.update_state,
            skill_linker=FakeSkillLinker(fails_for=(WASHING_CARS,)), country_of_user=Country.KENYA)

        # WHEN it tries to link the experience
        given_linker = FakeSkillLinker()
        actual_result = await link_pending_experiences(
            given_stale_state, update_state=given_store.update_state,
            skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect the claim to be rejected, so that no attempt goes uncounted
        assert len(actual_result.in_progress_uuids) == 1
        assert not given_linker.calls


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
        actual_result = await link_pending_experiences(given_state, update_state=given_recorder,
                                                       skill_linker=given_linker, country_of_user=Country.KENYA)

        # THEN expect both to have been linked concurrently and reported in LinkPendingResult
        assert given_linker.max_in_flight == 2
        exp0_uuid = given_state.experiences[0].uuid
        exp1_uuid = given_state.experiences[1].uuid
        assert actual_result == LinkPendingResult(linked_uuids=(exp0_uuid, exp1_uuid))
        # AND expect a claim update followed by a linked-skills update for each experience
        assert len(given_recorder.claim_updates()) == 2
        linked_updates = given_recorder.linked_updates()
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
        actual_result = await link_pending_experiences(given_state, update_state=given_recorder,
                                                       skill_linker=given_linker, country_of_user=Country.KENYA,
                                                       now=given_now)

        # THEN expect only the unleased experience to be linked and the leased one reported in_progress
        assert [call.experience_title for call in given_linker.calls] == [SELLING_TOMATOES]
        assert actual_result == LinkPendingResult(
            linked_uuids=(given_state.experiences[1].uuid,),
            in_progress_uuids=(given_state.experiences[0].uuid,),
        )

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
    async def test_concurrent_workers_only_link_experience_once(self):
        # GIVEN a persisted session with one PENDING, unleased experience in an InMemoryApplicationStateStore
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_store = InMemoryApplicationStateStore()
        given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_flow_state.experiences[0].skill_linking_status = "PENDING"
        given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
        given_app_state.conversation_flow_state = given_flow_state
        await given_store.save_state(given_app_state)
        given_linker = FakeSkillLinker()

        # AND two workers that both loaded the same unleased snapshot before either claimed the lease
        snapshot_a = given_flow_state.model_copy(deep=True)
        snapshot_b = given_flow_state.model_copy(deep=True)

        # WHEN both workers run link_pending_experiences concurrently
        actual_results = await asyncio.gather(
            link_pending_experiences(snapshot_a, update_state=given_store.update_state,
                                     skill_linker=given_linker, country_of_user=Country.KENYA, now=given_now),
            link_pending_experiences(snapshot_b, update_state=given_store.update_state,
                                     skill_linker=given_linker, country_of_user=Country.KENYA, now=given_now),
        )

        # THEN expect the skill linker to have been called exactly once
        assert len(given_linker.calls) == 1
        exp_uuid = given_flow_state.experiences[0].uuid
        assert sorted(r.linked_uuids for r in actual_results) == [(), (exp_uuid,)]
        assert sorted(r.in_progress_uuids for r in actual_results) == [(), (exp_uuid,)]
        # AND expect the experience to be persisted as LINKED in the store
        actual_state = await given_store.get_state(given_flow_state.session_id)
        assert actual_state.conversation_flow_state.experiences[0].skills_linked is True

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
        actual_result = await link_pending_experiences(given_state, update_state=given_recorder,
                                                       skill_linker=given_linker, country_of_user=Country.KENYA,
                                                       now=given_now)

        # THEN expect the first experience to have released its lease (and not written skills)
        exp0_uuid = given_state.experiences[0].uuid
        exp1_uuid = given_state.experiences[1].uuid
        assert actual_result == LinkPendingResult(linked_uuids=(exp1_uuid,), failed_uuids=(exp0_uuid,))
        exp0_release_updates = given_recorder.release_updates(exp0_uuid)
        assert len(exp0_release_updates) == 1
        assert exp0_release_updates[0].filter_conditions == {
            f"experiences.{exp0_uuid}": {"$exists": True},
            f"experiences.{exp0_uuid}.linking_started_at": {"$eq": given_now},
        }
        # AND expect the second experience to be persisted as LINKED
        linked_updates = given_recorder.linked_updates(exp1_uuid)
        assert len(linked_updates) == 1
        assert linked_updates[0].filter_conditions == {
            f"experiences.{exp1_uuid}": {"$exists": True},
            f"experiences.{exp1_uuid}.skill_linking_status": {"$ne": "LINKED"},
            f"experiences.{exp1_uuid}.linking_started_at": {"$eq": given_now},
            f"experiences.{exp1_uuid}.linking_input_version": {"$in": [0, None]},
        }

    @pytest.mark.asyncio
    async def test_claim_or_persist_db_failure_does_not_abort_siblings_and_releases_lease_on_persist_error(self):
        # GIVEN three pending experiences:
        # - exp0 fails on claim update_state
        # - exp1 fails on final persist update_state (and should release its lease)
        # - exp2 succeeds completely
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF),
                                        make_experience(CARING_FOR_A_RELATIVE, UNPAID))
        for experience in given_state.experiences:
            experience.skill_linking_status = "PENDING"
        exp0_uuid, exp1_uuid, exp2_uuid = [e.uuid for e in given_state.experiences]
        given_recorder = _UpdateRecorder()

        async def _flaky_update_state(session_id: int, updates: list[StateUpdate]) -> list[bool]:
            for update in updates:
                if f"experiences.{exp0_uuid}.linking_started_at" in update.set_fields:
                    raise RuntimeError("transient DB error on claim")
                if f"experiences.{exp1_uuid}.skill_linking_status" in update.set_fields:
                    raise RuntimeError("transient DB error on persist")
            return await given_recorder(session_id, updates)

        given_linker = FakeSkillLinker()

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=_flaky_update_state, skill_linker=given_linker,
                                       country_of_user=Country.KENYA, now=given_now)

        # THEN expect exp0 never called the linker, exp1 released its lease after persist failed, and exp2 persisted
        assert {call.experience_title for call in given_linker.calls} == {SELLING_TOMATOES, CARING_FOR_A_RELATIVE}
        assert len(given_recorder.release_updates(exp1_uuid)) == 1
        assert len(given_recorder.linked_updates(exp2_uuid)) == 1

    @pytest.mark.asyncio
    async def test_lease_release_failure_does_not_abort_siblings(self):
        # GIVEN two pending experiences, where exp0 fails linking AND its lease release also raises
        given_now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED),
                                        make_experience(SELLING_TOMATOES, SELF))
        given_state.experiences[0].skill_linking_status = "PENDING"
        given_state.experiences[1].skill_linking_status = "PENDING"
        exp0_uuid = given_state.experiences[0].uuid
        exp1_uuid = given_state.experiences[1].uuid
        given_recorder = _UpdateRecorder()

        async def _failing_release_update_state(session_id: int, updates: list[StateUpdate]) -> list[bool]:
            for update in updates:
                if (f"experiences.{exp0_uuid}.linking_started_at" in update.set_fields
                        and update.set_fields[f"experiences.{exp0_uuid}.linking_started_at"] is None):
                    raise RuntimeError("DB down during lease release")
            return await given_recorder(session_id, updates)

        given_linker = FakeSkillLinker(fails_for=(WASHING_CARS,))

        # WHEN pending experiences are linked
        await link_pending_experiences(given_state, update_state=_failing_release_update_state,
                                       skill_linker=given_linker, country_of_user=Country.KENYA, now=given_now)

        # THEN expect the error to be absorbed and the sibling experience to still be persisted
        assert len(given_recorder.linked_updates(exp1_uuid)) == 1

    @pytest.mark.asyncio
    async def test_persists_linked_skills_directly_to_explore_state(self):
        # GIVEN a persisted session whose experience is projected as LINKING_RANKING
        given_store = InMemoryApplicationStateStore()
        given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_flow_state.experiences[0].skill_linking_status = "PENDING"
        given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
        given_app_state.conversation_flow_state = given_flow_state
        project_to_explore_state(given_flow_state, given_app_state.explore_experiences_director_state)
        await given_store.save_state(given_app_state)
        given_linker = FakeSkillLinker()

        # WHEN link_pending_experiences runs
        actual_result = await link_pending_experiences(
            given_flow_state,
            update_state=given_store.update_state,
            skill_linker=given_linker,
            country_of_user=Country.KENYA,
        )

        # THEN expect explore_experiences_director_state to be persisted directly (no read-time sync needed)
        exp_uuid = given_flow_state.experiences[0].uuid
        assert actual_result == LinkPendingResult(linked_uuids=(exp_uuid,))
        actual_state = await given_store.get_state(given_flow_state.session_id)
        actual_explore = actual_state.explore_experiences_director_state
        assert actual_explore.experiences_state[exp_uuid].dive_in_phase == DiveInPhase.PROCESSED
        assert [s.preferredLabel for s in actual_explore.experiences_state[exp_uuid].experience.top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]
        assert len(actual_explore.explored_experiences) == 1
        assert actual_explore.explored_experiences[0].uuid == exp_uuid
        assert [s.preferredLabel for _, s in actual_explore.explored_experiences[0].top_skills] == [
            f"top skill of {WASHING_CARS}"
        ]

    @pytest.mark.asyncio
    async def test_explore_state_write_failure_does_not_release_lease_or_mark_failed(self):
        # GIVEN a pending experience whose flow-state write succeeds, but explore-state write raises
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences[0].skill_linking_status = "PENDING"
        exp_uuid = given_state.experiences[0].uuid
        given_recorder = _UpdateRecorder()

        async def _fail_explore_update(session_id: int, updates: list[StateUpdate]) -> list[bool]:
            if any(u.collection == Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE for u in updates):
                raise RuntimeError("transient error updating explore state")
            return await given_recorder(session_id, updates)

        # WHEN link_pending_experiences runs
        actual_result = await link_pending_experiences(
            given_state,
            update_state=_fail_explore_update,
            skill_linker=FakeSkillLinker(),
            country_of_user=Country.KENYA,
        )

        # THEN expect it to still be reported as linked and the lease NOT released
        assert actual_result == LinkPendingResult(linked_uuids=(exp_uuid,))
        assert not given_recorder.release_updates(exp_uuid)

    @pytest.mark.asyncio
    async def test_skips_explore_state_update_when_flow_linked_update_does_not_apply(self):
        # GIVEN a pending experience whose claim succeeds, but whose flow-state linked update matches nothing
        # (e.g. another path already linked it or merged it away)
        given_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_state.experiences[0].skill_linking_status = "PENDING"
        exp_uuid = given_state.experiences[0].uuid
        given_recorder = _UpdateRecorder()

        async def _reject_flow_linked_update(session_id: int, updates: list[StateUpdate]) -> list[bool]:
            if any(
                u.collection == Collections.CONVERSATION_FLOW_STATE
                and f"experiences.{exp_uuid}.skill_linking_status" in u.set_fields
                for u in updates
            ):
                given_recorder.calls.append((session_id, updates))
                return [False] * len(updates)
            return await given_recorder(session_id, updates)

        # WHEN link_pending_experiences runs
        actual_result = await link_pending_experiences(
            given_state,
            update_state=_reject_flow_linked_update,
            skill_linker=FakeSkillLinker(),
            country_of_user=Country.KENYA,
        )

        # THEN expect it to be skipped: no explore-state update, no lease release, empty LinkPendingResult
        assert actual_result == LinkPendingResult()
        assert not any(
            u.collection == Collections.EXPLORE_EXPERIENCES_DIRECTOR_STATE for u in given_recorder.all_updates
        )
        assert not given_recorder.release_updates(exp_uuid)

    @pytest.mark.asyncio
    async def test_expired_lease_reclaim_rejects_stale_worker_commit_without_clobbering_successor(self):  # pylint: disable=too-many-locals
        # GIVEN a persisted session with one PENDING experience
        given_store = InMemoryApplicationStateStore()
        given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_flow_state.experiences[0].skill_linking_status = "PENDING"
        given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
        given_app_state.conversation_flow_state = given_flow_state
        project_to_explore_state(given_flow_state, given_app_state.explore_experiences_director_state)
        await given_store.save_state(given_app_state)
        exp_uuid = given_flow_state.experiences[0].uuid

        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        given_t1 = given_t0 + timedelta(seconds=LINKING_LEASE_SECONDS + 10)
        worker_a_linking = asyncio.Event()
        release_worker_a = asyncio.Event()
        worker_b_linking = asyncio.Event()
        release_worker_b = asyncio.Event()

        class _PausingLinker(FakeSkillLinker):
            def __init__(self, started: asyncio.Event, gate: asyncio.Event) -> None:
                super().__init__()
                self._started = started
                self._gate = gate

            async def execute(self, *, experience_title, responsibilities, **kwargs):
                self._started.set()
                await self._gate.wait()
                return await super().execute(
                    experience_title=experience_title, responsibilities=responsibilities, **kwargs
                )

        # WHEN Worker A claims the experience and pauses in the linker
        task_a = asyncio.create_task(link_pending_experiences(
            given_flow_state.snapshot(),
            update_state=given_store.update_state,
            skill_linker=_PausingLinker(worker_a_linking, release_worker_a),
            country_of_user=Country.KENYA,
            now=given_t0,
        ))
        await worker_a_linking.wait()

        # AND Worker B reclaims the expired lease at t1 and pauses while still PENDING
        snapshot_b = (await given_store.get_state(given_flow_state.session_id)).conversation_flow_state
        task_b = asyncio.create_task(link_pending_experiences(
            snapshot_b,
            update_state=given_store.update_state,
            skill_linker=_PausingLinker(worker_b_linking, release_worker_b),
            country_of_user=Country.KENYA,
            now=given_t1,
        ))
        await worker_b_linking.wait()

        # AND Worker A resumes first and attempts to commit with its superseded lease
        release_worker_a.set()
        worker_a_result = await task_a

        # THEN Worker A is rejected without marking LINKED, clearing Worker B's lease, or touching explore state
        assert worker_a_result == LinkPendingResult()
        mid_state = await given_store.get_state(given_flow_state.session_id)
        mid_exp = mid_state.conversation_flow_state.experiences[0]
        assert mid_exp.skill_linking_status == "PENDING"
        assert mid_exp.linking_started_at == given_t1
        assert mid_state.explore_experiences_director_state.experiences_state[exp_uuid].dive_in_phase == (
            DiveInPhase.LINKING_RANKING
        )
        assert mid_state.explore_experiences_director_state.explored_experiences == []

        # WHEN Worker B resumes and commits
        release_worker_b.set()
        worker_b_result = await task_b

        # THEN Worker B commits successfully to both flow state and explore state
        assert worker_b_result == LinkPendingResult(linked_uuids=(exp_uuid,))
        actual_state = await given_store.get_state(given_flow_state.session_id)
        assert actual_state.conversation_flow_state.experiences[0].skills_linked is True
        assert actual_state.explore_experiences_director_state.experiences_state[exp_uuid].dive_in_phase == (
            DiveInPhase.PROCESSED
        )

    @pytest.mark.asyncio
    async def test_stale_worker_commit_is_rejected_after_in_place_revision_and_retry_succeeds(self):  # pylint: disable=too-many-locals
        # GIVEN a persisted session with one PENDING experience at linking_input_version 0
        given_store = InMemoryApplicationStateStore()
        given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_flow_state.experiences[0].skill_linking_status = "PENDING"
        given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
        given_app_state.conversation_flow_state = given_flow_state
        project_to_explore_state(given_flow_state, given_app_state.explore_experiences_director_state)
        await given_store.save_state(given_app_state)
        exp_uuid = given_flow_state.experiences[0].uuid

        given_t0 = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        worker_a_linking = asyncio.Event()
        release_worker_a = asyncio.Event()

        class _PausingLinker(FakeSkillLinker):
            async def execute(self, *, experience_title, responsibilities, **kwargs):
                worker_a_linking.set()
                await release_worker_a.wait()
                return await super().execute(
                    experience_title=experience_title, responsibilities=responsibilities, **kwargs
                )

        # WHEN Worker A claims the experience and pauses in the linker
        task_a = asyncio.create_task(link_pending_experiences(
            given_flow_state.snapshot(),
            update_state=given_store.update_state,
            skill_linker=_PausingLinker(),
            country_of_user=Country.KENYA,
            now=given_t0,
        ))
        await worker_a_linking.wait()

        # AND a concurrent turn revises the experience's title/responsibilities in place via diff_flow_state
        turn_before = (await given_store.get_state(given_flow_state.session_id)).conversation_flow_state
        turn_after = turn_before.snapshot()
        turn_after.experiences[0].title = "Managing car wash team"
        turn_after.experiences[0].responsibilities.append("Scheduled shifts")
        turn_update = diff_flow_state(turn_before, turn_after)
        assert turn_update is not None
        await given_store.update_state(given_flow_state.session_id, [turn_update])

        # AND Worker A resumes and tries to commit its stale result
        release_worker_a.set()
        worker_a_result = await task_a

        # THEN Worker A's commit is rejected and the experience stays PENDING with version 1 and cleared lease
        assert worker_a_result == LinkPendingResult()
        mid_state = await given_store.get_state(given_flow_state.session_id)
        mid_exp = mid_state.conversation_flow_state.experiences[0]
        assert mid_exp.skill_linking_status == "PENDING"
        assert mid_exp.linking_started_at is None
        assert mid_exp.linking_input_version == 1

        # WHEN a fresh linking pass runs on the revised experience
        retry_linker = FakeSkillLinker()
        retry_result = await link_pending_experiences(
            mid_state.conversation_flow_state,
            update_state=given_store.update_state,
            skill_linker=retry_linker,
            country_of_user=Country.KENYA,
            now=given_t0 + timedelta(seconds=5),
        )

        # THEN the revised experience is linked and persisted with the new title's skills
        assert retry_result == LinkPendingResult(linked_uuids=(exp_uuid,))
        assert [c.experience_title for c in retry_linker.calls] == ["Managing car wash team"]
        final_state = await given_store.get_state(given_flow_state.session_id)
        final_exp = final_state.conversation_flow_state.experiences[0]
        assert final_exp.skills_linked is True
        assert [s.preferredLabel for s in final_exp.top_skills] == ["top skill of Managing car wash team"]

    @pytest.mark.asyncio
    async def test_stale_snapshot_cannot_claim_after_in_place_revision(self):
        # GIVEN a persisted session where a turn revises the experience after Worker A loaded its snapshot
        given_store = InMemoryApplicationStateStore()
        given_flow_state = _given_state_with(make_experience(WASHING_CARS, WAGED))
        given_flow_state.experiences[0].skill_linking_status = "PENDING"
        given_app_state = ApplicationState.new_state(session_id=given_flow_state.session_id)
        given_app_state.conversation_flow_state = given_flow_state
        await given_store.save_state(given_app_state)
        stale_snapshot = given_flow_state.snapshot()

        turn_before = given_flow_state.snapshot()
        turn_after = turn_before.snapshot()
        turn_after.experiences[0].responsibilities.append("Handled cash register")
        turn_update = diff_flow_state(turn_before, turn_after)
        assert turn_update is not None
        await given_store.update_state(given_flow_state.session_id, [turn_update])

        # WHEN Worker A tries to link using the stale snapshot (version 0)
        given_linker = FakeSkillLinker()
        actual_result = await link_pending_experiences(
            stale_snapshot,
            update_state=given_store.update_state,
            skill_linker=given_linker,
            country_of_user=Country.KENYA,
        )

        # THEN claim is rejected without calling the linker
        assert not given_linker.calls
        assert actual_result == LinkPendingResult(in_progress_uuids=(given_flow_state.experiences[0].uuid,))
