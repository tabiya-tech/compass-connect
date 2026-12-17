"""
The simulated jobseekers the conversation evaluations interview, and the ground truth they are scored against.

A persona is a YAML file, not Python, for the same reason a flow is: product and research can add one
without touching code. ``ground_truth`` is what a careful human reading the transcript would say the
harness should have captured; the metrics compare the harness's ledger against it.
"""
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.app_config import DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
from app.countries import Country
from app.i18n.types import Locale

PERSONAS_DIR = Path(__file__).parent / "personas"

PERSONA_FILE_SUFFIX = ".yaml"


class GroundTruthExperience(BaseModel):
    """One piece of work the persona will talk about if they are asked the right question."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str
    """How a human reader would title it. Matching is fuzzy, so the wording need not be the harness's."""
    experience_type: str
    """The experience type ID the harness should settle on, from the flow's experience types spec."""
    key_responsibilities: list[str] = Field(default_factory=list)
    """What they do in that work. An LLM judge decides whether the harness captured each one."""


class GroundTruth(BaseModel):
    """What the harness should have ended up with, if it did its job."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    experiences: list[GroundTruthExperience] = Field(default_factory=list)
    expect_stop: bool = False
    """``True`` when the persona asks to stop part-way, so the interview must close for that reason."""


class Persona(BaseModel):
    """One simulated jobseeker, as a persona file declares them."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    flow_id: str = "compass_lite"
    region_context_id: str = DEFAULT_CONVERSATION_FLOW_REGION_CONTEXT_ID
    locale: Locale = Locale.EN_US
    country: Country = Country.KENYA
    simulated_user_prompt: str
    """The system instructions the simulated jobseeker answers from."""
    ground_truth: GroundTruth = Field(default_factory=GroundTruth)
    max_turns: int = 40
    """A safety net. An interview that needs more than this has already failed ``within_budget``."""

    @field_validator("country", mode="before")
    @classmethod
    def _country_named_either_way(cls, value: object) -> object:
        """
        Accept ``KENYA`` as well as ``Kenya``, because a persona file reads better with the name.

        An unknown country is still an error: :func:`app.countries.get_country_from_string` would
        quietly answer ``UNSPECIFIED``, and a persona interviewed for the wrong country would be
        scored as if nothing were wrong.
        """
        if isinstance(value, str) and value in Country.__members__:
            return Country[value]
        return value

    @property
    def expected_finish_reason(self) -> Literal["all_goals_met", "user_requested_stop"]:
        """How this persona's interview must end for ``closed_correctly`` to hold."""
        return "user_requested_stop" if self.ground_truth.expect_stop else "all_goals_met"


def load_persona(path: Path) -> Persona:
    """
    Read and validate one persona file.

    :raises ValueError: when the file is not valid YAML, is not a mapping, or its ``id`` does not
        equal its file name. The ID is used in report file names, so a mismatch would silently
        overwrite another persona's transcript.
    """
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"persona file {path} must contain a YAML mapping, got {type(data).__name__}")
    persona = Persona.model_validate(data)
    if persona.id != path.stem:
        raise ValueError(f"persona file {path} declares id '{persona.id}', "
                         f"which must equal its file name '{path.stem}'")
    return persona


def load_personas(*, personas_dir: Path = PERSONAS_DIR, only: list[str] | None = None) -> list[Persona]:
    """
    Every persona in ``personas_dir``, sorted by ID.

    :param personas_dir: Where the persona files are.
    :param only: When given, the IDs to keep. An ID with no file is an error, so a typo on the command
        line fails instead of quietly running fewer personas than asked for.
    """
    personas = [load_persona(path) for path in sorted(personas_dir.glob(f"*{PERSONA_FILE_SUFFIX}"))]
    if only is None:
        return personas

    by_id = {persona.id: persona for persona in personas}
    missing = [persona_id for persona_id in only if persona_id not in by_id]
    if missing:
        raise ValueError(f"unknown persona(s) {missing}; available: {sorted(by_id)}")
    return [by_id[persona_id] for persona_id in only]
