"""
Linking the harness's experiences to taxonomy skills, through the existing :class:`ISkillLinker`.

This is the ``link_skills`` tool of spec section 4.2. The planner stays pure and only names the
experiences that are ready; the call itself happens here, where the orchestrator can run them together
and survive a failure.

Nothing retries inside this module: in blocking mode an experience that failed keeps ``skills_linked = False``,
so the planner hands it back on the next turn and on the closing turn.

With ``execution: background`` neither mid-conversation turns nor the closing turn block on linking. A separate
request calls :func:`link_pending_experiences`, which links every pending experience and persists its skills
directly into ``conversation_flow_state`` via targeted ``update_state`` calls (releasing its lease on failure
so the next request can retry, up to ``MAX_LINKING_ATTEMPTS`` times unless the user asks for another attempt).
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import time
from typing import Any, Awaitable, Callable, Literal

from app.agent.agent_types import LLMStats
from app.agent.experience.experience_entity import ExperienceEntity, ResponsibilitiesData
from app.agent.experience.timeline import Timeline
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.linker import ISkillLinker, SkillLinkerResponse, SkillLinkerUnavailableError
from app.application_state import StateUpdate
from app.conversation_flows.state import (
    LINKER_TIMEOUT_SECONDS,
    LINKING_LEASE_SECONDS,
    MAX_LINKING_ATTEMPTS,
    ConversationFlowExperience,
    ConversationFlowState,
)
from app.conversation_flows.state_updates import (
    claim_skill_linking_update,
    linked_skills_explore_state_updates,
    linked_skills_update,
    release_skill_linking_update,
)
from app.countries import Country
from app.vector_search.esco_entities import SkillEntity
from common_libs.time_utilities import get_now, truncate_microseconds

UpdateStateFn = Callable[[int, list[StateUpdate]], Awaitable[list[bool]]]
_LinkOutcome = Literal["linked", "in_progress", "failed", "skipped"]


@dataclass(frozen=True)
class LinkPendingResult:
    """Outcome of one background skill-linking pass over a session's pending experiences."""
    linked_uuids: tuple[str, ...] = ()
    in_progress_uuids: tuple[str, ...] = ()
    failed_uuids: tuple[str, ...] = ()

logger = logging.getLogger(__name__)

_USER_EDITABLE_FIELDS = {
    "experience_title",
    "company",
    "location",
    "timeline",
    "work_type",
    "summary",
    "top_skills",
    "remaining_skills",
}
"""The :class:`ExperienceEntity` fields ``PATCH /experiences`` changes. Editing the top skills moves the others."""


def work_type_of(experience: ConversationFlowExperience) -> WorkType | None:
    """
    The legacy :class:`WorkType` of a harness experience, or ``None`` when there is no equal.

    A flow's experience types are its own: they are named by the ``experience_types`` spec, not by this
    enum. The ones that share a name map across; ``UNKNOWN`` and any type the backend does not have
    (``SELF_EMPLOYMENT``, which :class:`WorkType` does not define) map to ``None``, which both the skill
    linker and :class:`~app.agent.experience.experience_entity.ExperienceEntity` accept.
    """
    return WorkType.from_string_key(experience.experience_type)


def timeline_of(experience: ConversationFlowExperience) -> Timeline:
    """
    The experience's timeline as the linker and the rest of the backend take it.

    The harness holds it as free text, if at all. It is always a :class:`Timeline`, empty when the
    harness has none, because that is what the legacy flow stores and what the frontend reads
    (``timeline.start`` and ``timeline.end``, never a missing timeline).
    """
    return Timeline(start=experience.timeline or None)


def to_experience_entity(flow_experience: ConversationFlowExperience) -> ExperienceEntity:
    """One conversation flow experience as the entity the rest of the backend reads."""
    return ExperienceEntity(
        uuid=flow_experience.uuid,
        experience_title=flow_experience.title,
        normalized_experience_title=flow_experience.normalized_title,
        company=flow_experience.company,
        location=flow_experience.location,
        timeline=timeline_of(flow_experience),
        work_type=work_type_of(flow_experience),
        responsibilities=ResponsibilitiesData(responsibilities=list(flow_experience.responsibilities)),
        questions_and_answers=list(flow_experience.questions_and_answers),
        top_skills=list(flow_experience.top_skills),
        remaining_skills=list(flow_experience.remaining_skills),
    )


def to_editable_experience(flow_experience: ConversationFlowExperience) -> ExperienceEntity[tuple[int, SkillEntity]]:
    """One conversation flow experience as the person sees and edits it: the recorded one with their edits on top."""
    editable = get_editable_experience(to_experience_entity(flow_experience))
    if not flow_experience.user_edits:
        return editable
    return ExperienceEntity[tuple[int, SkillEntity]].model_validate(
        {**editable.model_dump(), **flow_experience.user_edits})


def user_edits_of(edited: ExperienceEntity[tuple[int, SkillEntity]],
                  flow_experience: ConversationFlowExperience) -> dict[str, Any]:
    """
    The editable fields of ``edited`` that differ from what the conversation recorded, ready to store as ``user_edits``.

    A field that is back to its recorded value is not an edit, so restoring the original leaves none.
    """
    recorded = get_editable_experience(to_experience_entity(flow_experience)).model_dump(include=_USER_EDITABLE_FIELDS)
    return {field: value for field, value in edited.model_dump(include=_USER_EDITABLE_FIELDS).items()
            if value != recorded[field]}


async def link_experiences(state: ConversationFlowState,
                           experience_ids: list[str],
                           *,
                           skill_linker: ISkillLinker,
                           country_of_user: Country) -> list[LLMStats]:
    """
    Link every named experience to skills, all at once, and write the result into ``state``.

    Each experience is linked on its own: one that fails is logged and left unlinked, and the others
    still get their skills. An experience with no responsibilities is still linked, because its title
    and its questions and answers are enough for the linker to work from.

    :param state: The session state. The linked experiences are updated in place.
    :param experience_ids: The experiences to link, as named by Stage 4.
    :param skill_linker: The linker this deployment is configured with.
    :param country_of_user: The country the skills are linked for.
    :return: The stats of every LLM call the linker made, for the turn's trace.
    """
    if not experience_ids:
        return []

    experiences = [experience for experience in (state.find_experience(_id) for _id in experience_ids)
                   if experience is not None]
    missing = len(experience_ids) - len(experiences)
    if missing:
        logger.warning("Session %s: %d experience(s) to link no longer exist and are skipped.",
                       state.session_id, missing)

    results = await asyncio.gather(
        *(_link_one(experience, skill_linker=skill_linker, country_of_user=country_of_user)
          for experience in experiences),
        return_exceptions=True,
    )

    llm_stats: list[LLMStats] = []
    for experience, result in zip(experiences, results):
        if isinstance(result, BaseException):
            if isinstance(result, SkillLinkerUnavailableError):
                llm_stats.extend(result.llm_stats)
            logger.error("Session %s: could not link skills for experience %s ('%s'): %s. "
                         "It stays unlinked and is tried again on a later turn.",
                         state.session_id, experience.experience_id, experience.title, result,
                         exc_info=result)
            continue
        llm_stats.extend(result)
    return llm_stats


async def _link_one(experience: ConversationFlowExperience,
                    *,
                    skill_linker: ISkillLinker,
                    country_of_user: Country) -> list[LLMStats]:
    """Link one experience and write its skills and normalized title into it."""
    response = await _call_linker(experience, skill_linker=skill_linker, country_of_user=country_of_user)
    _apply_skills(experience,
                  top_skills=list(response.top_skills),
                  remaining_skills=list(response.remaining_skills),
                  normalized_title=_normalized_title_of(response))
    logger.info("Linked experience %s ('%s') to %d top skills.",
                experience.experience_id, experience.title, len(experience.top_skills))
    return list(response.llm_stats)


async def _call_linker(experience: ConversationFlowExperience,
                       *,
                       skill_linker: ISkillLinker,
                       country_of_user: Country) -> SkillLinkerResponse:
    """Run the linker on one experience, without changing it."""
    return await skill_linker.execute(
        experience_title=experience.title,
        responsibilities=list(experience.responsibilities),
        work_type=work_type_of(experience),
        country_of_interest=country_of_user,
        questions_and_answers=list(experience.questions_and_answers),
        company_name=experience.company,
        location=experience.location,
        timeline=timeline_of(experience),
    )


def _normalized_title_of(response: SkillLinkerResponse) -> str | None:
    return response.title_candidates[0] if response.title_candidates else None


def _apply_skills(experience: ConversationFlowExperience,
                  *,
                  top_skills: list[SkillEntity],
                  remaining_skills: list[SkillEntity],
                  normalized_title: str | None) -> None:
    """Write the linker's result into an experience and mark it linked."""
    experience.top_skills = top_skills
    experience.remaining_skills = remaining_skills
    if normalized_title:
        experience.normalized_title = normalized_title
    experience.skill_linking_status = "LINKED"


# ==============================================================================
# execution: background
# ==============================================================================

async def link_pending_experiences(state: ConversationFlowState,  # pylint: disable=too-many-arguments,too-many-locals
                                   *,
                                   update_state: UpdateStateFn,
                                   skill_linker: ISkillLinker,
                                   country_of_user: Country,
                                   now: datetime | None = None,
                                   lease_seconds: int = LINKING_LEASE_SECONDS,
                                   linker_timeout_seconds: float = LINKER_TIMEOUT_SECONDS,
                                   retry_exhausted: bool = False) -> LinkPendingResult:
    """
    Link every ``PENDING`` experience that does not already have an active lease, and persist each
    experience's skills into ``conversation_flow_state`` and ``explore_experiences_director_state`` via
    targeted ``update_state`` calls.

    ``state`` is read, never mutated in place or saved in full: a turn may be running at the same time and
    both touch disjoint fields in ``conversation_flow_state``. One failure does not stop the others, and a
    failed experience releases its lease and stays unlinked for the next request. One that used up its attempts is
    reported as failed without running the linker again, so an experience that always fails is not retried forever.
    Only a user who asks for it (``retry_exhausted``) gets another attempt.

    :param state: The session state as it was loaded.
    :param update_state: Targeted partial-update callback (e.g. ``ApplicationStateStore.update_state``).
    :param skill_linker: The linker this deployment is configured with.
    :param country_of_user: The country the skills are linked for.
    :param now: Optional reference UTC timestamp (defaults to current UTC time).
    :param lease_seconds: Duration in seconds before an in-flight lease is treated as stale.
    :param linker_timeout_seconds: How long the linker may run on one experience. Must be shorter than the lease.
    :param retry_exhausted: Whether to also link the experiences that used up their attempts.
    :return: The UUIDs of experiences that were linked, left in progress (active lease), or failed.
    """
    current_time = truncate_microseconds(now or get_now())
    stale_before = current_time - timedelta(seconds=lease_seconds)

    in_progress_uuids: list[str] = []
    failed_uuids: list[str] = []
    to_link: list[ConversationFlowExperience] = []
    for experience in state.pending_skill_experiences:
        if experience.has_active_linking_lease(current_time, lease_seconds=lease_seconds):
            logger.info("Session %s: skipping experience %s ('%s') because an active linking lease is held.",
                        state.session_id, experience.experience_id, experience.title)
            in_progress_uuids.append(experience.uuid)
            continue
        if not retry_exhausted and experience.has_exhausted_linking_attempts(current_time, lease_seconds=lease_seconds):
            logger.warning("Session %s: not linking experience %s ('%s') again after %d attempts.",
                           state.session_id, experience.experience_id, experience.title, experience.linking_attempts)
            failed_uuids.append(experience.uuid)
            continue
        to_link.append(experience)

    outcomes = await asyncio.gather(*(_link_and_persist(state.session_id, experience,
                                                        update_state=update_state,
                                                        skill_linker=skill_linker,
                                                        country_of_user=country_of_user,
                                                        started_at=current_time,
                                                        stale_before=stale_before,
                                                        linker_timeout_seconds=linker_timeout_seconds)
                                      for experience in to_link))

    linked_uuids: list[str] = []
    for experience, outcome in zip(to_link, outcomes):
        if outcome == "linked":
            linked_uuids.append(experience.uuid)
        elif outcome == "in_progress":
            in_progress_uuids.append(experience.uuid)
        elif outcome == "failed":
            failed_uuids.append(experience.uuid)

    return LinkPendingResult(
        linked_uuids=tuple(linked_uuids),
        in_progress_uuids=tuple(in_progress_uuids),
        failed_uuids=tuple(failed_uuids),
    )


async def _release_lease(session_id: int,
                         experience: ConversationFlowExperience,
                         *,
                         update_state: UpdateStateFn,
                         started_at: datetime) -> None:
    try:
        await update_state(
            session_id,
            [release_skill_linking_update(experience.uuid, started_at=started_at)],
        )
    except Exception as release_error:  # pylint: disable=broad-exception-caught
        logger.warning("Session %s: failed to release linking lease for experience %s: %s",
                       session_id, experience.experience_id, release_error, exc_info=release_error)


async def _link_and_persist(session_id: int,  # pylint: disable=too-many-arguments,too-many-locals
                            experience: ConversationFlowExperience,
                            *,
                            update_state: UpdateStateFn,
                            skill_linker: ISkillLinker,
                            country_of_user: Country,
                            started_at: datetime,
                            stale_before: datetime,
                            linker_timeout_seconds: float) -> _LinkOutcome:
    try:
        claimed = await update_state(
            session_id,
            [claim_skill_linking_update(
                experience.uuid,
                started_at=started_at,
                stale_before=stale_before,
                expected_input_version=experience.linking_input_version,
                expected_attempts=experience.linking_attempts,
            )],
        )
    except Exception as error:  # pylint: disable=broad-exception-caught  # one failure must not stop the others
        logger.error("Session %s: failed to claim linking lease for experience %s ('%s'): %s.",
                     session_id, experience.experience_id, experience.title, error, exc_info=error)
        return "failed"

    if not claimed or not all(claimed):
        logger.info("Session %s: skipping experience %s ('%s') because another worker already claimed the lease.",
                    session_id, experience.experience_id, experience.title)
        return "in_progress"

    attempt = experience.linking_attempts + 1
    # Logged before the linker runs, so an attempt that kills the process leaves a trace.
    logger.info("Session %s: linking experience %s ('%s'), attempt %d (limit without a user retry: %d).",
                session_id, experience.experience_id, experience.title, attempt, MAX_LINKING_ATTEMPTS)
    linker_started_at = time.monotonic()
    try:
        async with asyncio.timeout(linker_timeout_seconds):
            response = await _call_linker(experience, skill_linker=skill_linker, country_of_user=country_of_user)
    except Exception as error:  # pylint: disable=broad-exception-caught  # one failure must not stop the others
        # %r because the message of a TimeoutError is empty
        logger.error("Session %s: could not link skills for experience %s ('%s') on attempt %d after %.1fs: %r. "
                     "Releasing its lease.",
                     session_id, experience.experience_id, experience.title, attempt,
                     time.monotonic() - linker_started_at, error, exc_info=error)
        await _release_lease(session_id, experience, update_state=update_state, started_at=started_at)
        return "failed"

    linker_duration_seconds = time.monotonic() - linker_started_at
    normalized_title = _normalized_title_of(response)
    flow_update = linked_skills_update(
        experience.uuid,
        top_skills=list(response.top_skills),
        remaining_skills=list(response.remaining_skills),
        normalized_title=normalized_title,
        started_at=started_at,
        expected_input_version=experience.linking_input_version,
    )
    try:
        flow_applied = await update_state(session_id, [flow_update])
    except Exception as error:  # pylint: disable=broad-exception-caught  # one failure must not stop the others
        logger.error("Session %s: failed to persist linked skills for experience %s ('%s'): %s. "
                     "Releasing its lease.",
                     session_id, experience.experience_id, experience.title, error, exc_info=error)
        await _release_lease(session_id, experience, update_state=update_state, started_at=started_at)
        return "failed"

    if not flow_applied or not all(flow_applied):
        logger.info("Session %s: skipping explore-state update for experience %s ('%s') because it was "
                    "already linked, removed, reclaimed by another worker, or revised by a newer turn.",
                    session_id, experience.experience_id, experience.title)
        return "skipped"

    linked_experience = experience.model_copy(update={
        "top_skills": list(response.top_skills),
        "remaining_skills": list(response.remaining_skills),
        "normalized_title": normalized_title or experience.normalized_title,
        "skill_linking_status": "LINKED",
    })
    explore_updates = linked_skills_explore_state_updates(to_experience_entity(linked_experience),
                                                          editable=to_editable_experience(linked_experience))
    try:
        await update_state(session_id, explore_updates)
    except Exception as error:  # pylint: disable=broad-exception-caught  # flow state already holds the skills
        logger.warning("Session %s: persisted linked skills for experience %s ('%s') in flow state, "
                       "but failed to update explore state: %s.",
                       session_id, experience.experience_id, experience.title, error, exc_info=error)

    logger.info("Session %s: linked experience %s ('%s') to %d top skills in background in %.1fs on attempt %d.",
                session_id, experience.experience_id, experience.title, len(response.top_skills),
                linker_duration_seconds, attempt)
    return "linked"
