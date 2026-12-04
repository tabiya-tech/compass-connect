"""
POC: the Compass Lite A/B test.

On a user's first conversation message, the backend assigns them an arm from shuffled blocks (see
`features.compass_lite`), and stores it on their preferences under `experiments.compass_experience`. From then on
the stored arm wins, on every device. When the `compass_lite` feature is not enabled, everyone gets classic.

The resolved variant is bound to `compass_experience_ctx_var` (Langfuse tag) and set as a Sentry tag, so
quality scores and errors can be split by arm.
"""

import logging
from typing import Optional

import sentry_sdk

from app.context_vars import compass_experience_ctx_var
from app.conversations.types import CompassExperience
from app.users.repositories import IUserPreferenceRepository
from app.users.types import Experiments
from features.compass_lite.assignment import get_compass_experience_assigner

logger = logging.getLogger(__name__)

COMPASS_EXPERIENCE_EXPERIMENT_KEY = "compass_experience"
"""The key the variant is stored under in `user_preferences.experiments`, and the Sentry/Langfuse tag name."""


def _stored_compass_experience(experiments: Optional[Experiments]) -> Optional[CompassExperience]:
    value = (experiments or {}).get(COMPASS_EXPERIENCE_EXPERIMENT_KEY)
    try:
        return CompassExperience(value) if value else None
    except ValueError:
        return None


async def resolve_compass_experience(*,
                                     user_id: str,
                                     experiments: Optional[Experiments],
                                     user_preferences_repository: IUserPreferenceRepository) -> CompassExperience:
    """
    Decide which experience the user gets, persist it the first time, and tag the request with it.

    :param user_id: The user making the request.
    :param experiments: The user's experiments, already loaded from their preferences.
    :param user_preferences_repository: Used to persist the arm the first time.
    :return: The stored arm if there is one, else a newly assigned one, else (feature disabled) classic.
    """
    experience = _stored_compass_experience(experiments)
    assigner = get_compass_experience_assigner()
    if experience is None and assigner is not None:
        try:
            experience = await assigner.draw()
            await user_preferences_repository.set_experiment_by_user_id(
                user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, experience.value)
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the user gets classic for this message, and we try again on the next one
            logger.warning("Failed to assign the compass experience to the user: %s", e)
            experience = None

    experience = experience or CompassExperience.CLASSIC
    compass_experience_ctx_var.set(experience.value)
    sentry_sdk.set_tag(COMPASS_EXPERIENCE_EXPERIMENT_KEY, experience.value)
    return experience
