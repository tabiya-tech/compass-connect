"""
The Extractor's prompt (Stage 2).

The system prompt is session-static and built only from the pinned bundle: the core extraction rules,
then the experience types and how to tell them apart, then the topics, then the flow's own extraction
rules, then the region's glossary. It deliberately carries no interview style rules and no sequencing
(spec section 3: prompt isolation), so a change to how questions are *worded* cannot regress how
answers are *read*.

The user message carries the transcript first, then the ledger and what the last question asked
about, which both change every turn (spec section 6.1).
"""
from textwrap import dedent

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import (
    UNKNOWN_EXPERIENCE_TYPE,
    ExperienceTypesConfig,
    FlowConfig,
    RegionContextConfig,
)
from app.conversation_flows.state import CurrentTarget, ExtractionIntent, ConversationFlowState
from app.conversation_flows.stages.prompts import cached_by_bundle, ledger, transcript

_ROLE_AND_CORE_RULES_HEAD = dedent("""\
    # Your role

    You read one answer from a conversation and record what it says. You never speak to the person and
    you never write a question. Your only output is the structured result described below.

    # Core rules

    - Read only the latest answer of the person. The earlier turns are context that tells you what the
      latest answer refers to, but anything they said earlier has already been recorded.
    - Record only what the person actually said. Never add work, tasks, tools or details they did not
      mention, and never guess what someone in that line of work usually does.
    - Keep the person's own words. Do not translate their terms into formal job titles.
    - Check the ledger before you record anything. If an experience is already there, add to it with
      `add_responsibilities` or `update_experience` instead of adding it again. If a task is already
      listed on that experience, do not list it again in other words.
    - One answer can mention several pieces of work. Emit one `add_experience` call for each.
    - An answer that mentions no work at all produces no tool calls.

    # Think first

    Write your `reasoning` before anything else: what the person said, which experiences in the ledger
    it refers to, and what is genuinely new. Then classify the answer and emit the tool calls.

    # Classifying the answer (`intent`)

    """)

_TOOLS_AND_TYPE_RULES = dedent(f"""\
    # The tools

    - `add_experience(title, experience_type, responsibilities, company, location, timeline)`: the
      person mentioned a piece of work that is not in the ledger. The title is a short name for the work
      in their own words. Put any tasks they described in the same answer into `responsibilities`, or
      leave it empty if they only named the work.
    - `add_responsibilities(experience_id, responsibilities)`: the person described what they did in a
      piece of work that is already in the ledger.
    - `update_experience(experience_id, title, experience_type, merge_into_id, company, location, timeline)`:
      correct the title or the type of an experience in the ledger, for example once an answer settles a
      type that was `{UNKNOWN_EXPERIENCE_TYPE}`, add or correct its company, location or timeline, or set `merge_into_id`
      when two entries turn out to be the same work.
    - `mark_topic_covered(topic, reason, note)`: only when the person says outright that there is
      nothing (more) of that kind, such as "no, none" (`reason: none_reported`) or "that is all"
      (`reason: user_confirmed_complete`). Never use it because an answer was short, vague or unclear,
      and never use it on the same answer that reports work of that kind.

    In `add_experience` and `update_experience`, `company` is who the work was for or the name of the
    business, `location` is the place where they did it, and `timeline` is when they did it. Fill in each
    one only when the person said it, in their own words and as short as they allow ("Mama Njeri's
    kiosk", "Kisumu", "2019 to 2021"), and leave it out otherwise. If they say it about work that is
    already in the ledger, use `update_experience`, together with `add_responsibilities` when they also
    described tasks.

    # Choosing the type

    Every experience needs a type from the list below. Use `{UNKNOWN_EXPERIENCE_TYPE}` when what they
    said does not settle which one it is. Never guess a type to avoid `{UNKNOWN_EXPERIENCE_TYPE}`.""")

INTENT_DESCRIPTIONS: dict[ExtractionIntent, str] = {
    "PROVIDED_TARGET_INFO": "they answered the question that was just asked.",
    "PROVIDED_OTHER_TOPIC_INFO": "they gave information about work, but not what was asked about.",
    "RULED_OUT_TOPIC": "they said they have not done the kind of work that was asked about.",
    "NO_MORE_INFO": "they said they have nothing more to add.",
    "ASKED_CLARIFICATION": "they did not answer, they asked what the question means.",
    "VAGUE_OR_OFF_TOPIC": "the answer is unrelated, or too vague to record anything from.",
    "USER_REQUESTED_STOP": "they asked to end the conversation.",
}
"""What each ``intent`` means. Shared with the decision model, so both classify an answer the same way."""


def _render_intents() -> str:
    """The meaning of each intent, as a list."""
    return "\n".join(f"- `{intent}`: {description}" for intent, description in INTENT_DESCRIPTIONS.items())


_ROLE_AND_CORE_RULES = f"{_ROLE_AND_CORE_RULES_HEAD}{_render_intents()}\n\n{_TOOLS_AND_TYPE_RULES}"


@cached_by_bundle
def build_system_prompt(bundle: FlowBundle) -> str:
    """
    The Extractor's session-static system prompt for ``bundle``.

    It is identical on every turn of a session, which is what lets a provider serve it from its prefix
    cache. The result is memoized on the bundle's content hashes.
    """
    sections = [
        _ROLE_AND_CORE_RULES,
        _render_experience_types(bundle.experience_types.config),
        _render_topics(bundle.flow.config),
        _render_extraction_rules(bundle.flow.config),
        render_region(bundle.region_context.config),
    ]
    return "\n\n".join(section for section in sections if section)


def build_user_message(*,
                       state: ConversationFlowState,
                       conversation: list[tuple[str, str]],
                       user_message: str) -> str:
    """
    The Extractor's per-turn user message: the transcript first, then the ledger and what the last
    question asked about.

    :param state: The state as it stands before this turn is recorded, rendered as the ledger. Its
        ``turn_tracking.current_target`` is what the question this answer replies to asked about.
    :param conversation: The transcript, including the pair this turn's ``user_message`` closes.
    :param user_message: The answer to extract from. It is already the last answer of ``conversation``;
        it is named here so the instruction points at one line.
    :return: The user message.
    """
    answer_label = transcript.latest_answer_label(conversation)
    blocks = [
        "# Conversation so far",
        transcript.render(conversation),
        "# What has been recorded so far",
        ledger.render(state),
        render_current_target(state),
        "# Your task",
        f"Extract only from `{answer_label}`, the latest answer:",
        user_message,
    ]
    return "\n\n".join(block for block in blocks if block)


def render_current_target(state: ConversationFlowState) -> str:
    """
    What the question the latest answer replies to asked about, so the model does not have to work out
    from the wording which topic a "no, none" rules out or which experience a list of tasks belongs to.
    """
    target = state.turn_tracking.current_target
    description = _describe_target(state, target) if target is not None else ""
    if not description:
        return ""
    return "\n\n".join(["# What the last question asked about", description])


def _describe_target(state: ConversationFlowState, target: CurrentTarget) -> str:
    if target.kind in ("topic", "topic_follow_up") and target.id is not None:
        return (f"The topic `{target.id}`. This is the topic `PROVIDED_TARGET_INFO` and `RULED_OUT_TOPIC` "
                f"refer to, and the one to mark covered if the person says there is nothing (more) of it.")
    if target.kind in ("experience", "unknown_type") and target.id is not None:
        experience = state.find_experience(target.id)
        if experience is None:
            return ""
        asked_for = "what kind of work it was" if target.kind == "unknown_type" else "what they did in it"
        return (f'The experience {experience.experience_id} ("{experience.title}"): {asked_for}. What they '
                f"say about this work belongs to this experience.")
    if target.kind == "breadth":
        return "Any other work the person has done, not one topic or one experience."
    return ""


def _render_experience_types(types_config: ExperienceTypesConfig) -> str:
    lines = ["# Experience types", ""]
    lines.extend(f"- `{experience_type.id}`: {experience_type.description}"
                 for experience_type in types_config.types)
    lines.append(f"- `{UNKNOWN_EXPERIENCE_TYPE}`: it is not yet clear which of the above this is.")
    if types_config.disambiguation_rules:
        lines.extend(["", "## Telling them apart", "", render_disambiguation_rules(types_config)])
    return "\n".join(lines)


def render_disambiguation_rules(types_config: ExperienceTypesConfig) -> str:
    """How to tell the experience types apart, as a list. Shared with the decision model."""
    return "\n".join(f"- {rule}" for rule in types_config.disambiguation_rules)


def _render_topics(flow: FlowConfig) -> str:
    if not flow.topics:
        return ""
    lines = ["# Topics", "",
             "The conversation covers these topics. Use a topic's id when you call `mark_topic_covered`.", ""]
    for topic in flow.topics:
        lines.append(f"- `{topic.id}` ({topic.label}): covers {', '.join(f'`{covered}`' for covered in topic.covers)}")
    return "\n".join(lines)


def _render_extraction_rules(flow: FlowConfig) -> str:
    if not flow.guidance.extraction_rules:
        return ""
    lines = ["# How to write what you record", ""]
    lines.extend(f"- {rule}" for rule in flow.guidance.extraction_rules)
    return "\n".join(lines)


def render_region(region: RegionContextConfig) -> str:
    """Where the person is and the local terms they may use, as a section. Shared with the decision model."""
    lines = ["# Local terms", "", f"The person is in {region.region}."]
    if region.glossary:
        lines.extend(["", "These local terms may appear in their answers:", ""])
        lines.extend(f"- {term}: {meaning}" for term, meaning in region.glossary.items())
    return "\n".join(lines)
