"""Shared matching-service types.

`MatchingRequest` is the body sent to the matching service's `POST /match`, and
`CompassMatchingResult` is the unified form its response is mapped into, so that
consumers (jobs route, recommender agent) do not depend on the wire format.
"""

from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field

MatchingAlgorithmVersion = Literal["v1"]


class Skill(BaseModel):
    preferred_label: str = Field(serialization_alias="preferredLabel")
    origin_uuid: str = Field(serialization_alias="originUUID")
    proficiency: float


class SkillsVector(BaseModel):
    top_skills: list[Skill]


class PreferenceVector(BaseModel):
    # Values are in [0, 1] and 0.5 is neutral; 0 means a strong aversion. Optional
    # dimensions default to None so they are left out of the request and the matching
    # service treats them as neutral.
    earnings_per_month: float
    task_content: Optional[float] = None
    physical_demand: float
    work_flexibility: Optional[float] = None
    social_interaction: float
    career_growth: float
    social_meaning: Optional[float] = None
    bws_scores: Optional[dict] = None
    top_10_bws: Optional[List[str]] = None


class MatchingRequest(BaseModel):
    user_id: Optional[str] = None
    city: Optional[str] = None
    province: Optional[str] = None
    skills_vector: SkillsVector = Field(default_factory=SkillsVector)
    skill_groups_origin_uuids: List[str] = Field(default_factory=list)
    preference_vector: PreferenceVector


    def to_json(self) -> dict:
        return self.model_dump(exclude_none=True, by_alias=True)


class CompassOccupation(BaseModel):
    """Career-path (occupation) recommendation."""

    uuid: str
    origin_uuid: Optional[str] = None
    rank: int
    label: str
    description: Optional[str] = None
    is_eligible: bool = True
    final_score: Optional[float] = None
    justification: Optional[str] = None
    province: Optional[str] = None

    raw: dict[str, Any] = Field(default_factory=dict)
    """Full original payload from the matching service for fields not surfaced above."""

    model_config = {"extra": "allow"}


class CompassOpportunity(BaseModel):
    """Job opportunity recommendation."""

    uuid: str
    rank: int
    opportunity_title: str = ""
    url: Optional[str] = None
    employer: Optional[str] = None
    location: Optional[str] = None
    final_score: Optional[float] = None
    is_eligible: bool = True
    justification: Optional[str] = None
    description: Optional[str] = None
    contract_type: Optional[str] = None
    salary_text: Optional[str] = None
    matched_skill_labels: list[str] = Field(default_factory=list)

    raw: dict[str, Any] = Field(default_factory=dict)
    """Full original payload from the matching service for fields not surfaced above."""

    model_config = {"extra": "allow"}


class CompassSkillGap(BaseModel):
    """Skill gap recommendation."""

    skill_id: str
    skill_label: str
    proximity_score: Optional[float] = None
    job_unlock_count: Optional[int] = None
    combined_score: Optional[float] = None
    reasoning: Optional[str] = None

    model_config = {"extra": "allow"}


class CompassMatchingResult(BaseModel):
    """Unified matching-service output."""

    user_id: str
    algorithm_version: MatchingAlgorithmVersion
    occupations: list[CompassOccupation] = Field(default_factory=list)
    opportunities: list[CompassOpportunity] = Field(default_factory=list)
    skill_gaps: list[CompassSkillGap] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    """Algorithm-specific extras."""

    model_config = {"extra": "allow"}
