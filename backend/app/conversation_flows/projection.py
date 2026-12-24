"""
Projecting the conversation flow's experiences into the legacy :class:`ExploreExperiencesAgentDirectorState`.

The conversation flow keeps its own, flow-shaped ledger. Everything else in the backend reads experiences from
the explore-experiences state: the Skills Report, ``GET /experiences``, the chat sidebar, the phase
data that decides where a returning session starts, and the metrics recorder. Rather than teach each
of them about a second source, every conversation flow turn writes its experiences into that state, and they all
keep working unchanged.

The projection is one-way (conversation flow -> legacy) and idempotent: it is keyed on the experience ``uuid``,
so running it after every turn refreshes the same entries instead of piling up new ones, and an entry
whose experience was merged away is removed. An experience the person deleted stays deleted. An edit
the person makes through ``GET/PATCH /experiences`` while the conversation is still running is
overwritten by the next turn, because until the interview ends the conversation flow ledger is the source of truth.
"""
from app.agent.experience.experience_entity import ExperienceEntity, ResponsibilitiesData
from app.agent.experience.upgrade_experience import get_editable_experience
from app.agent.explore_experiences_agent_director import (
    ConversationPhase,
    DiveInPhase,
    ExperienceState,
    ExploreExperiencesAgentDirectorState,
)
from app.conversation_flows.skills import timeline_of, work_type_of
from app.conversation_flows.state import ConversationFlowExperience, ConversationFlowState


def sync_linked_skills_to_explore_state(flow_state: ConversationFlowState,
                                        target: ExploreExperiencesAgentDirectorState) -> None:
    """
    Sync newly background-linked skills from ``flow_state`` into ``target`` in memory for read endpoints
    (such as ``GET /experiences``) called before the next turn projects ``flow_state``.

    Only updates experiences that already exist in ``target`` and do not yet have ``top_skills``, so
    post-interview user edits in ``target.explored_experiences`` and ``target.deleted_experiences``
    are never overwritten.
    """
    if target.explored_experiences is None:
        return
    explored_by_uuid = {experience.uuid: experience for experience in target.explored_experiences}
    deleted_by_uuid = {experience.uuid: experience for experience in target.deleted_experiences}
    for flow_experience in flow_state.experiences:
        if not flow_experience.skills_linked:
            continue
        exp_state = target.experiences_state.get(flow_experience.uuid)
        if exp_state is None or exp_state.experience.top_skills:
            continue
        entity = to_experience_entity(flow_experience)
        exp_state.experience.top_skills = list(entity.top_skills)
        exp_state.experience.remaining_skills = list(entity.remaining_skills)
        if entity.normalized_experience_title:
            exp_state.experience.normalized_experience_title = entity.normalized_experience_title
        for editable_target in (explored_by_uuid.get(flow_experience.uuid),
                                deleted_by_uuid.get(flow_experience.uuid)):
            if editable_target is not None and not editable_target.top_skills:
                editable = get_editable_experience(entity)
                editable_target.top_skills = editable.top_skills
                editable_target.remaining_skills = editable.remaining_skills
                if editable.normalized_experience_title:
                    editable_target.normalized_experience_title = editable.normalized_experience_title


def project_to_explore_state(flow_state: ConversationFlowState,
                             target: ExploreExperiencesAgentDirectorState) -> None:
    """
    Write every conversation flow experience into ``target`` as an :class:`ExperienceEntity`.

    :param flow_state: The conversation flow state to read from.
    :param target: The explore-experiences state to write into, updated in place.
    """
    if target.explored_experiences is None:
        # None marks a state saved before the field existed; an empty list is the "nothing yet" value.
        target.explored_experiences = []
    deleted_uuids = {experience.uuid for experience in target.deleted_experiences}

    # An experience merged into another one is gone from the conversation flow ledger. Without this, its last
    # projection would stay behind and show up twice in the Skills Report, once on its own and once
    # inside the experience it was merged into.
    flow_uuids = {experience.uuid for experience in flow_state.experiences}
    target.explored_experiences = [experience for experience in target.explored_experiences
                                   if experience.uuid in flow_uuids]
    target.experiences_state = {uuid: experience_state
                                for uuid, experience_state in target.experiences_state.items()
                                if uuid in flow_uuids}

    explored_by_uuid = {experience.uuid: index
                        for index, experience in enumerate(target.explored_experiences)}

    for flow_experience in flow_state.experiences:
        if flow_experience.uuid in deleted_uuids:
            continue
        entity = to_experience_entity(flow_experience)
        target.experiences_state[entity.uuid] = ExperienceState(dive_in_phase=DiveInPhase.PROCESSED,
                                                                experience=entity)
        editable = get_editable_experience(entity)
        index = explored_by_uuid.get(entity.uuid)
        if index is None:
            target.explored_experiences.append(editable)
        else:
            target.explored_experiences[index] = editable

    if target.experiences_state:
        # The only other phase is COLLECT_EXPERIENCES. The conversation flow collects and explores in one go, so
        # once there is an experience to show, the session is past collecting as far as the UI is concerned.
        target.conversation_phase = ConversationPhase.DIVE_IN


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
