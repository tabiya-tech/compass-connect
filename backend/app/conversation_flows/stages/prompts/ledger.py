"""
The state ledger: what the harness has recorded so far, as compact text for a prompt.

The Extractor reads it to avoid recording the same experience or the same task twice, and to find the
``experience_id`` an update belongs to. It is the dynamic part of the user message and therefore comes
last, after the transcript (spec section 6.1).

Like everything in this package it is flow-agnostic: it renders whatever experiences and topics the
pinned specs produced.
"""
from app.conversation_flows.state import EXPERIENCE_DETAIL_FIELDS, ConversationFlowExperience, ConversationFlowState

NO_EXPERIENCES = "(none recorded yet)"
NO_RESPONSIBILITIES = "(no tasks recorded yet)"


def render(state: ConversationFlowState) -> str:
    """
    Render the experiences and the topic coverage of ``state``.

    :param state: The session state as it stands before this turn is recorded.
    :return: The ledger as text, with an experiences block and a topic-coverage block.
    """
    return "\n".join([
        "Experiences recorded so far:",
        _render_experiences(state.experiences),
        "",
        "Topic coverage so far:",
        _render_topic_coverage(state),
    ])


def _render_experiences(experiences: list[ConversationFlowExperience]) -> str:
    if not experiences:
        return NO_EXPERIENCES
    return "\n".join(_render_experience(experience) for experience in experiences)


def _render_experience(experience: ConversationFlowExperience) -> str:
    lines = [f'- {experience.experience_id} | "{experience.title}" '
             f'| type: {experience.experience_type} | status: {experience.status}']
    details = [f"{field}: {detail}" for field in EXPERIENCE_DETAIL_FIELDS if (detail := getattr(experience, field))]
    if details:
        lines.append(f"    ({' | '.join(details)})")
    if experience.responsibilities:
        lines.extend(f"    - {responsibility}" for responsibility in experience.responsibilities)
    else:
        lines.append(f"    {NO_RESPONSIBILITIES}")
    return "\n".join(lines)


def _render_topic_coverage(state: ConversationFlowState) -> str:
    lines = []
    for topic_id, coverage in state.topic_coverage.items():
        line = f"- {topic_id}: {coverage.status}"
        if coverage.note:
            line += f" ({coverage.note})"
        lines.append(line)
    return "\n".join(lines)
