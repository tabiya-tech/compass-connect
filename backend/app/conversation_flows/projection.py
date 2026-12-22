"""
Projecting the harness's experiences into the legacy :class:`ExploreExperiencesAgentDirectorState`.

The harness keeps its own, flow-shaped ledger. Everything else in the backend reads experiences from
the explore-experiences state: the Skills Report, ``GET /experiences``, the chat sidebar, the phase
data that decides where a returning session starts, and the metrics recorder. Rather than teach each
of them about a second source, every harness turn writes its experiences into that state, and they all
keep working unchanged.

The projection is one-way (harness -> legacy) and idempotent: it is keyed on the experience ``uuid``,
so running it after every turn refreshes the same entries instead of piling up new ones, and an entry
whose experience was merged away is removed. An experience the person deleted stays deleted. An edit
the person makes through ``GET/PATCH /experiences`` while the conversation is still running is
overwritten by the next turn, because until the interview ends the harness ledger is the source of truth.
"""
import logging

from app.agent.experience.experience_entity import ExperienceEntity, ResponsibilitiesData
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import (
    ConversationPhase,
    DiveInPhase,
    ExperienceState,
    ExploreExperiencesAgentDirectorState,
)
from app.conversation_flows.linked_skills_repository import ILinkedSkillsRepository
from app.conversation_flows.skills import merge_linked_skills, timeline_of, work_type_of
from app.conversation_flows.state import HarnessExperience, HarnessSessionState

logger = logging.getLogger(__name__)


async def merge_and_project_linked_skills(harness: HarnessSessionState,
                                         target: ExploreExperiencesAgentDirectorState,
                                         repository: ILinkedSkillsRepository) -> list[str]:
    """
    Take in the skills the frontend's link request found, and project them so every reader of ``target`` sees them.

    Both states are only changed in memory. A caller that saves them deletes the returned rows afterwards;
    one that does not (``GET /experiences``) leaves them for the next turn.

    Only skills that were applied trigger the projection. A row that was not applied, such as one that arrived
    after the interview ended, must not rewrite ``target``, or it would hide edits the user has saved since.

    :return: The ``experience_id`` of every row ``harness`` no longer needs, to delete once it is saved.
    """
    merged = merge_linked_skills(harness, await repository.find_linked(harness.session_id))
    if merged.applied:
        project_to_explore_state(harness, target)
    return merged.done_with


def project_to_explore_state(harness: HarnessSessionState,
                             target: ExploreExperiencesAgentDirectorState) -> None:
    """
    Write every harness experience into ``target`` as an :class:`ExperienceEntity`.

    :param harness: The harness session state to read from.
    :param target: The explore-experiences state to write into, updated in place.
    """
    if target.explored_experiences is None:
        # None marks a state saved before the field existed; an empty list is the "nothing yet" value.
        target.explored_experiences = []
    deleted_uuids = {experience.uuid for experience in target.deleted_experiences}

    # An experience merged into another one is gone from the harness ledger. Without this, its last
    # projection would stay behind and show up twice in the Skills Report, once on its own and once
    # inside the experience it was merged into.
    harness_uuids = {experience.uuid for experience in harness.experiences}
    target.explored_experiences = [experience for experience in target.explored_experiences
                                   if experience.uuid in harness_uuids]
    target.experiences_state = {uuid: experience_state
                                for uuid, experience_state in target.experiences_state.items()
                                if uuid in harness_uuids}

    explored_by_uuid = {experience.uuid: index
                        for index, experience in enumerate(target.explored_experiences)}

    for harness_experience in harness.experiences:
        if harness_experience.uuid in deleted_uuids:
            continue
        entity = to_experience_entity(harness_experience)
        target.experiences_state[entity.uuid] = ExperienceState(dive_in_phase=DiveInPhase.PROCESSED,
                                                                experience=entity)
        editable = get_editable_experience(entity)
        index = explored_by_uuid.get(entity.uuid)
        if index is None:
            target.explored_experiences.append(editable)
        else:
            target.explored_experiences[index] = editable

    if target.experiences_state:
        # The only other phase is COLLECT_EXPERIENCES. The harness collects and explores in one go, so
        # once there is an experience to show, the session is past collecting as far as the UI is concerned.
        target.conversation_phase = ConversationPhase.DIVE_IN


def to_experience_entity(harness_experience: HarnessExperience) -> ExperienceEntity:
    """One harness experience as the entity the rest of the backend reads."""
    return ExperienceEntity(
        uuid=harness_experience.uuid,
        experience_title=harness_experience.title,
        normalized_experience_title=harness_experience.normalized_title,
        company=harness_experience.company,
        location=harness_experience.location,
        timeline=timeline_of(harness_experience),
        work_type=work_type_of(harness_experience),
        responsibilities=ResponsibilitiesData(responsibilities=list(harness_experience.responsibilities)),
        questions_and_answers=list(harness_experience.questions_and_answers),
        top_skills=list(harness_experience.top_skills),
        remaining_skills=list(harness_experience.remaining_skills),
    )
