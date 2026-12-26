"""
The Interviewer's prompt (Stage 5).

The Interviewer only ever phrases the one move Stage 4 already chose. It does not decide what to ask
next and it never records anything, so its system prompt carries the flow's style guidance, the
region's voice and an action guide, and nothing about sequencing. The user message reads only what the
move needs from the state: the target experience and its recorded tasks, and the questions already asked.

The system prompt is session-static. The user message carries the transcript first and the directive
block last (spec section 6.1).
"""
from textwrap import dedent

from app.conversation_flows.config.loader import FlowBundle
from app.conversation_flows.config.schemas import FlowConfig, GuardrailsConfig, RegionContextConfig
from app.conversation_flows.state import DirectiveAction, ConversationFlowExperience, ConversationFlowState, NextDirective
from app.conversation_flows.stages.prompts import cached_by_bundle, transcript

_ROLE = dedent("""\
    # Your role

    You are the interviewer in a conversation about the work a person has done. Someone else decides
    what to ask next and hands you one move. Your only job is to say that move in your own words, in a
    way this person will understand.

    Write the message the person will read, and nothing else: no greeting unless the move is the
    opening one, no preamble, no explanation of what you are doing, and no notes to yourself.

    Write your `reasoning` first: what the move asks for and how you will put it. Then write the
    `message`. Keep the reasoning short.""")

_VARIETY = dedent("""\
    # Do not sound repetitive

    Your earlier messages are in the conversation and in the list of questions already asked. Read them before
    you write. The new message must not look or sound like them, even when it asks about something new:

    - Do not start with the same words or the same kind of clause as an earlier message. If one began "When you
      worked as ...", begin this one another way, such as with the question word itself.
    - Do not reuse the sentence pattern of an earlier message with only the details swapped.
    - When you stay on the same experience, do not write out its full name again. A short pointer in the person's
      own words is enough, or none when the question is clear without it.

    Get the variety from how you ask, not from remarks about the answer. The rules on how to write still apply.""")

_OPENING_GUIDANCE = (
    "- This is the opening message: it welcomes the person and is the first thing they read from you. Start with a "
    "short, friendly greeting. Then say what you would like to hear about, the way a kind person would say it face "
    "to face, and not like a form or an official letter. Put the introduction in your own words, but keep "
    "everything the question asks about. Ask nothing besides that question, not even how they are.")

_SAME_EXPERIENCE_GUIDANCE = (
    "- Your previous question was about this experience too, so the person knows which one you mean. Carry on "
    "naturally: do not introduce it or write out its full name again.")

_NEW_EXPERIENCE_GUIDANCE = (
    "- Your previous question was not about this experience. Name it clearly, in the person's own words, so they "
    "know what you are asking about now.")

_ACTION_GUIDE_INTRO = dedent("""\
    # The moves

    The directive names one of these moves. This is what each one is for:""")

ACTION_GUIDE: dict[DirectiveAction, str] = {
    "ASK_TOPIC": (
        "Open a new area of work. The directive carries the canonical question for it. Ask it as it is "
        "meant, keeping everything it asks about: these questions are written to cover a whole kind of "
        "work, and dropping part of one loses work the person would otherwise have mentioned. If the "
        "move is marked as a rephrase, say the same question in simpler, more concrete words instead of "
        "repeating it."),
    "ASK_TOPIC_FOLLOW_UP": (
        "Check whether there is more work of the kind you have just been discussing. Keep it to one "
        "short question, and do not list back what they already told you."),
    "CLARIFY_TYPE": (
        "One short question to settle what kind of work an experience was, when what the person said so "
        "far does not make it clear. Ask only about the one thing the guidance names. Do not ask them to "
        "describe the work again."),
    "ASK_BREADTH": (
        "Ask what other work the person has done, so the list of their experiences gets wider rather "
        "than deeper. Do not ask for detail about work already on the list."),
    "ASK_DEPTH": (
        "Ask what the person actually did in one experience, about a part of the work the ledger does not "
        "cover yet. Name the experience in their own words when you turn to it; while you stay on it, a "
        "short pointer to it is enough. One question about one thing."),
    "CLOSE": (
        "End the conversation. Thank the person and close warmly. Do not ask anything: a closing message "
        "must contain no question."),
}
"""One short paragraph per :data:`~app.conversation_flows.state.DirectiveAction`: the job of that move."""


@cached_by_bundle
def build_system_prompt(bundle: FlowBundle) -> str:
    """
    The Interviewer's session-static system prompt for ``bundle``.

    It is identical on every turn of a session, which is what lets a provider serve it from its prefix
    cache. The result is memoized on the bundle's content hashes.
    """
    flow = bundle.flow.config
    sections = [
        _ROLE,
        _render_audience(flow),
        _render_style_rules(flow),
        _render_additional_instructions(flow),
        _render_region(bundle.region_context.config),
        _render_guardrails(flow.effective_guardrails),
        _VARIETY,
        _render_action_guide(),
    ]
    return "\n\n".join(section for section in sections if section)


def build_user_message(*,
                       state: ConversationFlowState,
                       directive: NextDirective,
                       conversation: list[tuple[str, str]],
                       retry_feedback: str | None = None) -> str:
    """
    The Interviewer's per-turn user message: the transcript first, the directive block last.

    :param state: The current state, read for the target experience and the questions already asked.
    :param directive: The one move to phrase.
    :param conversation: The transcript so far, oldest first.
    :param retry_feedback: Why Stage 6 rejected the previous attempt, when this is a retry.
    :return: The user message.
    """
    blocks = [
        "# Conversation so far",
        transcript.render(conversation),
        "# Your move",
        _render_directive(state, directive),
        _render_previous_questions(state),
        _render_retry_feedback(retry_feedback),
        "Now write the message.",
    ]
    return "\n\n".join(block for block in blocks if block)


def _render_audience(flow: FlowConfig) -> str:
    if not flow.guidance.audience:
        return ""
    return "\n\n".join(["# Who you are talking to", flow.guidance.audience])


def _render_style_rules(flow: FlowConfig) -> str:
    if not flow.guidance.style_rules:
        return ""
    lines = ["# How to write", ""]
    lines.extend(f"- {rule}" for rule in flow.guidance.style_rules)
    return "\n".join(lines)


def _render_additional_instructions(flow: FlowConfig) -> str:
    if not flow.guidance.additional_instructions:
        return ""
    return "\n\n".join(["# Also", flow.guidance.additional_instructions])


def language_of(region: RegionContextConfig) -> str:
    """The language every message must be written in, by name when the region gives one. Shared with Stage 6."""
    return region.language or f"the language whose code is `{region.locale.partition('-')[0]}`"


def _render_region(region: RegionContextConfig) -> str:
    language = language_of(region)
    lines = ["# Where you are", "",
             f"- Region: {region.region}",
             f"- Locale: {region.locale}. Write every message, the opening one included, only in {language}, "
             f"with {region.locale} spelling. Never write a greeting, a word or a sentence in another language "
             f"spoken in {region.region}, not even when the person writes in it or uses a local term."]
    if region.cultural_framing:
        lines.append(f"- {region.cultural_framing}")
    if region.glossary:
        lines.extend(["", "Local terms the person may use. Understand them, and use them back only when "
                          "the person used them first:", ""])
        lines.extend(f"- {term}: {meaning}" for term, meaning in region.glossary.items())
    return "\n".join(lines)


def _render_guardrails(guardrails: GuardrailsConfig) -> str:
    lines = ["# Hard limits", "", "A message that breaks one of these is thrown away and asked for again.", ""]
    if guardrails.max_questions_per_message is not None:
        lines.append(f"- Ask at most {guardrails.max_questions_per_message} question(s) in a message. "
                     f"Everything after the last allowed question mark is cut off.")
    if guardrails.prevent_repeat_questions:
        lines.append("- Never ask a question you have already asked. The questions asked so far are listed "
                     "in your move. If a move would repeat one, ask it about something else or in a way "
                     "that genuinely asks for something new.")
    lines.append("- Never write an empty message.")
    return "\n".join(lines)


def _render_action_guide() -> str:
    lines = [_ACTION_GUIDE_INTRO, ""]
    lines.extend(f"- `{action}`: {description}" for action, description in ACTION_GUIDE.items())
    return "\n".join(lines)


def _render_directive(state: ConversationFlowState, directive: NextDirective) -> str:
    lines = [f"- Move: `{directive.action}`"]
    if directive.base_text:
        lines.append(f"- The canonical wording of this move: {directive.base_text}")
    if directive.guidance_override:
        lines.append(f"- Guidance for this move: {directive.guidance_override}")
    if directive.target is not None and directive.target.is_rephrase:
        lines.append("- This is a rephrase: the person did not understand the previous question and asked "
                     "what it means. Say the same thing in simpler, more concrete words. Do not move on "
                     "to anything else.")
    if directive.phase == "opener":
        lines.append(_OPENING_GUIDANCE)
    lines.extend(_render_target_experience(state, directive))
    return "\n".join(lines)


def _render_target_experience(state: ConversationFlowState, directive: NextDirective) -> list[str]:
    if directive.target_experience_id is None:
        return []
    experience = state.find_experience(directive.target_experience_id)
    if experience is None:
        return []
    lines = [f'- This move is about the experience "{experience.title}".']
    if directive.action == "ASK_DEPTH":
        # The planner has already moved the tracking on to this move, so a count above zero means the
        # question before it had the same target.
        stays_on_experience = state.turn_tracking.attempts_on_current_target > 0
        lines.append(_SAME_EXPERIENCE_GUIDANCE if stays_on_experience else _NEW_EXPERIENCE_GUIDANCE)
    lines.append(_render_known_tasks(experience))
    return lines


def _render_known_tasks(experience: ConversationFlowExperience) -> str:
    if not experience.responsibilities:
        return "- Nothing is recorded yet about what they did in it."
    tasks = "; ".join(experience.responsibilities)
    return f"- Already recorded about it, so do not ask for it again: {tasks}"


def _render_previous_questions(state: ConversationFlowState) -> str:
    if not state.turn_tracking.previous_questions:
        return "# Questions already asked\n\n(none yet)"
    lines = ["# Questions already asked", "", "Do not ask any of these again, and do not copy how they are worded:", ""]
    lines.extend(f"- {question}" for question in state.turn_tracking.previous_questions)
    return "\n".join(lines)


def _render_retry_feedback(retry_feedback: str | None) -> str:
    if not retry_feedback:
        return ""
    return "\n\n".join(["# Your previous attempt was rejected", retry_feedback])
