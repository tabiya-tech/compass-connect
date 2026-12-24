"""
Builders the metric and threshold tests share: a turn trace, a session state and an experience.

Each builder takes only what the test under way is about, so a test for the fallback rate says
nothing about topics, and a test for topic coverage says nothing about guardrails.
"""
from app.agent.agent_types import LLMStats
from app.agent.experience.experience_entity import ExperienceEntity, ResponsibilitiesData
from app.agent.experience.work_type import WorkType
from app.conversation_flows.config.loader import load_flow_bundle
from app.conversation_flows.state import (
    AskMode,
    CurrentTarget,
    DirectiveAction,
    FinishReason,
    GuardrailResult,
    ConversationFlowExperience,
    ConversationFlowState,
    TurnTrace,
    NextDirective,
    TopicStatus,
)
from app.vector_search.esco_entities import SkillEntity

LITE_FLOW_ID = "compass_lite"
REGION_CONTEXT_ID = "kenya_en"
SESSION_ID = 1

# The ids the bundled specs declare. The evaluations name them rather than repeating the strings,
# so a spec rename shows up in one place.
PAID_TOPIC = "paid_for_someone_else"
OWN_ACCOUNT_TOPIC = "own_account"
UNPAID_TOPIC = "unpaid"

WAGED = "FORMAL_SECTOR_WAGED_EMPLOYMENT"
SELF = "SELF_EMPLOYMENT"
UNPAID_TYPE = "UNSEEN_UNPAID"
UNKNOWN_TYPE = "UNKNOWN"


def a_state(*,  # pylint: disable=too-many-arguments  # a builder: every field is an opt-in
            experiences: list[ConversationFlowExperience] | None = None,
            topic_statuses: dict[str, TopicStatus] | None = None,
            questions_used: int = 0,
            max_questions: int | None = None,
            finished: bool = True,
            finish_reason: FinishReason | None = "all_goals_met") -> ConversationFlowState:
    """A finished session state, with only what the test is about filled in."""
    state = ConversationFlowState.new(SESSION_ID, load_flow_bundle(LITE_FLOW_ID, REGION_CONTEXT_ID))
    state.experiences = list(experiences or [])
    state.turn_tracking.questions_used = questions_used
    if max_questions is not None:
        state.turn_tracking.max_questions = max_questions
    for topic_id, status in (topic_statuses or {}).items():
        state.topic_coverage[topic_id].status = status
    state.finished = finished
    state.finish_reason = finish_reason
    return state


def an_experience(title: str,
                  *,
                  experience_type: str = "FORMAL_SECTOR_WAGED_EMPLOYMENT",
                  responsibilities: list[str] | None = None,
                  skills_linked: bool = True,
                  top_skills: list[str] | None = None) -> ConversationFlowExperience:
    """One experience in the harness's own ledger. ``top_skills=[]`` builds one the linker returned nothing for."""
    labels = ["a linked skill"] if top_skills is None else top_skills
    return ConversationFlowExperience(experience_id=f"exp_{abs(hash(title)) % 1000}",
                             title=title,
                             experience_type=experience_type,
                             responsibilities=list(responsibilities or []),
                             skill_linking_status="LINKED" if skills_linked else "NOT_READY",
                             top_skills=[a_skill(label) for label in labels])


def a_skill(preferred_label: str) -> SkillEntity:
    """One taxonomy skill, with only the fields the report reads filled in meaningfully."""
    return SkillEntity(id=f"id-{preferred_label}", UUID=f"uuid-{preferred_label}",
                       preferredLabel=preferred_label, altLabels=[], description="",
                       score=1.0, skillType="skill/competence")


def an_entity(title: str, *, work_type: WorkType | None = WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
              uuid: str = "11111111-1111-1111-1111-111111111111") -> ExperienceEntity:
    """One experience as the rest of the backend reads it, i.e. after the projection."""
    return ExperienceEntity(uuid=uuid,
                            experience_title=title,
                            work_type=work_type,
                            responsibilities=ResponsibilitiesData(responsibilities=[]),
                            top_skills=[a_skill("a linked skill")])


def a_trace(*,  # pylint: disable=too-many-arguments  # a builder: every field is an opt-in
            action: DirectiveAction = "ASK_DEPTH",
            ask_mode: AskMode = "adapted",
            target_experience_id: str | None = None,
            message: str = "What did you do there?",
            violations: list[str] | None = None,
            used_fallback: bool = False,
            is_error_turn: bool = False,
            llm_calls: int = 1,
            prompt_tokens: int = 100,
            response_tokens: int = 20) -> TurnTrace:
    """One turn as the orchestrator logs it."""
    return TurnTrace(
        directive=NextDirective(action=action,
                                ask_mode=ask_mode,
                                target=CurrentTarget(kind="experience", id=target_experience_id)
                                if target_experience_id else None,
                                phase="depth",
                                reason="depth_new",
                                target_experience_id=target_experience_id),
        guardrail=GuardrailResult(message=message, action=action,
                                  violations=list(violations or []), used_fallback=used_fallback),
        llm_calls=[LLMStats(prompt_token_count=prompt_tokens,
                            response_token_count=response_tokens,
                            response_time_in_sec=0.5)
                   for _ in range(llm_calls)],
        is_error_turn=is_error_turn,
    )
