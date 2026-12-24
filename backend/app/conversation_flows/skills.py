"""
Linking the harness's experiences to taxonomy skills, through the existing :class:`ISkillLinker`.

This is the ``link_skills`` tool of spec section 4.2. The planner stays pure and only names the
experiences that are ready; the call itself happens here, where the orchestrator can run them together
and survive a failure.

Nothing retries inside this module: an experience that failed keeps ``skills_linked = False``, so the
planner hands it back on the next turn and on the closing turn.

With ``execution: background`` the turn does not link. The frontend calls :func:`link_for_frontend` with a
request of its own, which leaves the skills in an :class:`ILinkedSkillsRepository`, and
:func:`merge_linked_skills` moves them into the state wherever the state is read next.
"""
import asyncio
import logging
from datetime import datetime, timezone

from pydantic import BaseModel, Field

from app.agent.agent_types import LLMStats
from app.agent.experience.timeline import Timeline
from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.linker import ISkillLinker, SkillLinkerResponse
from app.conversation_flows.linked_skills_repository import ILinkedSkillsRepository, LinkedSkills
from app.conversation_flows.state import ConversationFlowExperience, ConversationFlowState
from app.countries import Country
from app.vector_search.esco_entities import SkillEntity

logger = logging.getLogger(__name__)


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
    apply_skills(experience,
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


def apply_skills(experience: ConversationFlowExperience,
                 *,
                 top_skills: list[SkillEntity],
                 remaining_skills: list[SkillEntity],
                 normalized_title: str | None) -> None:
    """Write the linker's result into an experience and mark it linked."""
    experience.top_skills = top_skills
    experience.remaining_skills = remaining_skills
    if normalized_title:
        experience.normalized_title = normalized_title
    experience.skills_linked = True


# ==============================================================================
# execution: background
# ==============================================================================

class MergedLinkedSkills(BaseModel):
    """What :func:`merge_linked_skills` did with the rows of a session."""
    applied: list[str] = Field(default_factory=list)
    """The experiences whose skills the state took in, by ``experience_id``."""
    done_with: list[str] = Field(default_factory=list)
    """
    The ``experience_id`` of every row the state no longer needs, applied or not, so the caller can delete them
    once the state is saved.
    """


def merge_linked_skills(state: ConversationFlowState, linked: list[LinkedSkills]) -> MergedLinkedSkills:
    """
    Move the skills the link request found into the state.

    A row whose experience is gone (merged away), already linked (by the closing turn) or another one with the
    same ID (the session was reset since) is not applied, but it is still done with. Only an experience whose
    skills were applied stops waiting for the frontend.

    :param state: The session state, updated in place.
    :param linked: The rows of this session.
    :return: Which experiences were applied, and which rows can be deleted.
    """
    merged = MergedLinkedSkills()
    for row in linked:
        merged.done_with.append(row.experience_id)
        experience = state.find_experience(row.experience_id)
        if experience is None or experience.skills_linked or experience.uuid != row.experience_uuid:
            continue
        apply_skills(experience,
                     top_skills=list(row.top_skills),
                     remaining_skills=list(row.remaining_skills),
                     normalized_title=row.normalized_title)
        merged.applied.append(row.experience_id)
    state.experiences_awaiting_skills = [experience_id for experience_id in state.experiences_awaiting_skills
                                         if experience_id not in merged.applied]
    return merged


async def link_for_frontend(state: ConversationFlowState,
                            *,
                            repository: ILinkedSkillsRepository,
                            skill_linker: ISkillLinker,
                            country_of_user: Country) -> None:
    """
    Link the experiences the last turn left to the frontend, and save the skills to ``repository``.

    ``state`` is read, never saved: a turn may be running at the same time and would overwrite it. An
    experience that is linked already is skipped. Another request may be linking the same experiences: both
    run, and the one that finishes last saves over the other. One that fails saves nothing, so the next request
    or the closing turn links it.

    :param state: The session state as it was saved.
    :param repository: Where the skills are left for :func:`merge_linked_skills`.
    :param skill_linker: The linker this deployment is configured with.
    :param country_of_user: The country the skills are linked for.
    """
    experiences = [experience for experience in (state.find_experience(experience_id)
                                                 for experience_id in state.experiences_awaiting_skills)
                   if experience is not None and not experience.skills_linked]
    await asyncio.gather(*(_link_and_save(state.session_id, experience, repository=repository,
                                          skill_linker=skill_linker, country_of_user=country_of_user)
                           for experience in experiences))


async def _link_and_save(session_id: int,
                         experience: ConversationFlowExperience,
                         *,
                         repository: ILinkedSkillsRepository,
                         skill_linker: ISkillLinker,
                         country_of_user: Country) -> None:
    try:
        response = await _call_linker(experience, skill_linker=skill_linker, country_of_user=country_of_user)
    except Exception as error:  # pylint: disable=broad-exception-caught  # one failure must not stop the others
        logger.error("Session %s: could not link skills for experience %s ('%s'): %s. "
                     "It is linked again by the next request or the closing turn.",
                     session_id, experience.experience_id, experience.title, error, exc_info=error)
        return

    await repository.save_linked(LinkedSkills(session_id=session_id,
                                              experience_id=experience.experience_id,
                                              experience_uuid=experience.uuid,
                                              linked_at=datetime.now(timezone.utc),
                                              top_skills=list(response.top_skills),
                                              remaining_skills=list(response.remaining_skills),
                                              normalized_title=_normalized_title_of(response)))
    logger.info("Session %s: linked experience %s ('%s') to %d top skills for the frontend.",
                session_id, experience.experience_id, experience.title, len(response.top_skills))
