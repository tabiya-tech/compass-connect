"""
The personalised job matches of one user: the logic behind `GET /jobs/matched` (the user's own jobs page) and
`GET /integration/users/{external_id}/job-matches` (a partner fetching the matches of a user it sent).
"""

import asyncio
import logging

from app.agent.recommender_advisor_agent.skills_extractor import SkillsExtractor
from app.job_preferences.service import IJobPreferencesService
from app.jobs.service import MatchedJobDocument, MatchedJobsResponse, SkillsSource
from app.matching.matching_types import CompassOpportunity, PreferenceVector, Skill, SkillsVector
from app.matching.service import MatchingService
from app.programme_skills.repository import ProgrammeSkillsRepository
from app.user_profile.repository import UserProfileRepository

logger = logging.getLogger(__name__)


def _build_skills_vector(programme_skills_doc) -> SkillsVector:
    """Build the matching-service skills vector from a programme_skills document."""
    if not programme_skills_doc:
        return SkillsVector(top_skills=[])
    return SkillsVector(
        top_skills=[
            Skill(
                preferred_label=skill.preferredLabel,
                origin_uuid=skill.originUUID,
                proficiency=0.8,
            )
            for skill in programme_skills_doc.skills
        ]
    )


def _build_skills_vector_from_experiences(experiences) -> SkillsVector:
    """Aggregate the user's S&I-extracted skills into a matching-service skills vector.

    `origin_uuid` can be empty for ESCO entities lacking the upstream link; we keep the entry
    in that case (the matching service treats it as an unknown-origin skill) rather than dropping it.
    """
    if not experiences:
        return SkillsVector(top_skills=[])
    extracted = SkillsExtractor().extract_skills_vector(experiences)
    return SkillsVector(
        top_skills=[
            Skill(
                preferred_label=s["preferred_label"],
                origin_uuid=s.get("origin_uuid") or "",
                proficiency=s.get("proficiency", 0.5),
            )
            for s in extracted.get("skills", [])
            if s.get("preferred_label")
        ]
    )


def _build_preference_vector(prefs) -> PreferenceVector:
    """Build the matching-service preference vector from the user's JobPreferences.

    Falls back to neutral (0.5) defaults when the user has no recorded preferences,
    since the matching service requires the core preference dimensions.
    """
    if prefs is None:
        return PreferenceVector(
            earnings_per_month=0.5,
            physical_demand=0.5,
            social_interaction=0.5,
            career_growth=0.5,
        )
    return PreferenceVector(
        earnings_per_month=prefs.financial_importance,
        task_content=prefs.task_preference_importance,
        physical_demand=0.5,
        work_flexibility=prefs.work_life_balance_importance,
        social_interaction=0.5,
        career_growth=prefs.career_advancement_importance,
        social_meaning=prefs.social_impact_importance,
    )


def _matched_user_skill_labels(opp: CompassOpportunity) -> list[str]:
    """The labels of the user's skills that the job matched on: the user skill behind each essential skill of the job
    that met the matching threshold. Without repeats. (The optional skills are not listed: the matching service
    names the job's skill there, not the user's.)"""
    matched_skills = opp.raw.get("matched_skills") or {}
    labels = (m.get("best_user_skill_label") for m in matched_skills.get("essential_skill_matches") or []
              if m.get("meets_threshold"))
    return list(dict.fromkeys(label for label in labels if label))


def _enrich_matched_jobs(
    opportunities: list[CompassOpportunity],
) -> list[MatchedJobDocument]:
    """Map CompassOpportunity entries from the matching service to MatchedJobDocument.

    All surfaced fields come straight from the matching-service recommendation; Compass no
    longer joins against a local jobs collection (it no longer owns one), so `category` and
    `posted_date` are populated only when the matching service includes them.
    """
    results: list[MatchedJobDocument] = []
    for opp in opportunities:
        results.append(
            MatchedJobDocument(
                uuid=opp.uuid or None,
                opportunity_title=opp.opportunity_title or None,
                location=opp.location,
                contract_type=opp.contract_type,
                URL=opp.url,
                final_score=opp.final_score,
                justification=opp.justification,
                rank=opp.rank or None,
                employer=opp.employer,
                matched_skills=_matched_user_skill_labels(opp),
            )
        )
    return results


async def find_matches_for_user(
    *,
    user_id: str,
    limit: int,
    user_profile_repo: UserProfileRepository,
    programme_skills_repo: ProgrammeSkillsRepository,
    job_preferences_service: IJobPreferencesService,
    matching_service: MatchingService,
) -> MatchedJobsResponse:
    """
    Match the user's skills against the jobs of the matching service.

    Prefers the skills of the user's latest skills conversation (`s&i`); falls back to the skills of the user's
    programme (`programme`); and returns no matches with `skills_source="none"` when there are none, without calling
    the matching service (it returns generic fallback matches for an empty profile).

    :raises MatchingServiceError: when the matching service fails
    """
    # Fetch session id and personal data in parallel
    session_id, personal_data = await asyncio.gather(
        user_profile_repo.get_latest_session_id(user_id),
        user_profile_repo.get_personal_data(user_id),
    )
    province = personal_data.get("province") if personal_data else None

    # Prefer live S&I-extracted skills; fall back to programme catalog skills.
    experiences = (
        await user_profile_repo.get_explored_experience_entities(session_id)
        if session_id is not None
        else None
    )
    skills_source: SkillsSource
    if experiences:
        skills_vector = _build_skills_vector_from_experiences(experiences)
        skills_source = "s&i"
    else:
        programme_name = personal_data.get("programme_name") if personal_data else None
        programme_skills_doc = (
            await programme_skills_repo.find_by_programme_name(programme_name)
            if programme_name
            else None
        )
        skills_vector = _build_skills_vector(programme_skills_doc)
        skills_source = "programme" if skills_vector.top_skills else "none"

    # Short-circuit: no skills to match on → don't call the matching service. The caller renders an explanatory
    # empty state from skills_source=none.
    if not skills_vector.top_skills:
        logger.info("matched-jobs request user=%s skills_source=none — returning empty without calling matching "
                    "service", user_id)
        return MatchedJobsResponse(matches=[], skills_source="none")

    prefs = (
        await job_preferences_service.get_by_session(session_id)
        if session_id is not None
        else None
    )
    preference_vector = _build_preference_vector(prefs)

    logger.info(
        "matched-jobs request user=%s skills_source=%s skills_count=%d has_prefs=%s",
        user_id, skills_source, len(skills_vector.top_skills), prefs is not None,
    )

    matching_result = await matching_service.generate_recommendations(
        youth_id=user_id,
        city=None,
        province=str(province) if province else None,
        skills_vector=skills_vector,
        preference_vector=preference_vector,
    )
    # Map the matching-service opportunities to the response shape. Fields come straight from the recommendation;
    # Compass no longer joins a local jobs DB.
    results = _enrich_matched_jobs(matching_result.opportunities[:limit])

    logger.info("matched-jobs response user=%s skills_source=%s matches_count=%d", user_id, skills_source,
                len(results))
    return MatchedJobsResponse(matches=results, skills_source=skills_source)
