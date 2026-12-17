"""
Linking the harness's experiences to taxonomy skills, through the existing :class:`ISkillLinker`.

This is the ``link_skills`` tool of spec section 4.2. The planner stays pure and only names the
experiences that are ready; the call itself happens here, where the orchestrator can run them together
and survive a failure.

Nothing retries inside this module: an experience that failed keeps ``skills_linked = False``, so the
planner hands it back on the next turn and on the closing turn.
"""
import asyncio
import logging

from app.agent.agent_types import LLMStats
from app.agent.experience.timeline import Timeline
from app.agent.experience.work_type import WorkType
from app.agent.skill_linker.linker import ISkillLinker
from app.conversation_flows.state import HarnessExperience, HarnessSessionState
from app.countries import Country

logger = logging.getLogger(__name__)


def work_type_of(experience: HarnessExperience) -> WorkType | None:
    """
    The legacy :class:`WorkType` of a harness experience, or ``None`` when there is no equal.

    A flow's experience types are its own: they are named by the ``experience_types`` spec, not by this
    enum. The ones that share a name map across; ``UNKNOWN`` and any type the backend does not have
    (``SELF_EMPLOYMENT``, which :class:`WorkType` does not define) map to ``None``, which both the skill
    linker and :class:`~app.agent.experience.experience_entity.ExperienceEntity` accept.
    """
    return WorkType.from_string_key(experience.experience_type)


def timeline_of(experience: HarnessExperience) -> Timeline:
    """
    The experience's timeline as the linker and the rest of the backend take it.

    The harness holds it as free text, if at all. It is always a :class:`Timeline`, empty when the
    harness has none, because that is what the legacy flow stores and what the frontend reads
    (``timeline.start`` and ``timeline.end``, never a missing timeline).
    """
    return Timeline(start=experience.timeline or None)


async def link_experiences(state: HarnessSessionState,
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


async def _link_one(experience: HarnessExperience,
                    *,
                    skill_linker: ISkillLinker,
                    country_of_user: Country) -> list[LLMStats]:
    """Link one experience and write its skills and normalized title into it."""
    response = await skill_linker.execute(
        experience_title=experience.title,
        responsibilities=list(experience.responsibilities),
        work_type=work_type_of(experience),
        country_of_interest=country_of_user,
        questions_and_answers=list(experience.questions_and_answers),
        company_name=experience.company,
        location=experience.location,
        timeline=timeline_of(experience),
    )
    experience.top_skills = list(response.top_skills)
    experience.remaining_skills = list(response.remaining_skills)
    if response.title_candidates:
        experience.normalized_title = response.title_candidates[0]
    experience.skills_linked = True
    logger.info("Linked experience %s ('%s') to %d top skills.",
                experience.experience_id, experience.title, len(experience.top_skills))
    return list(response.llm_stats)
