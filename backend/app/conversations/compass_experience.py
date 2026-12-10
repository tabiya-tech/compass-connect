"""
POC: the Compass Lite A/B test.

The frontend reads the `compass_experience` Remote Config parameter (attached to a Firebase A/B Testing
experiment) and sends it with every conversation message. The first variant we see for a user is stored on
their preferences under `experiments.compass_experience`, and from then on the stored one wins, so a user
never switches arm halfway through, even if Remote Config changes.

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
                                     requested: Optional[CompassExperience],
                                     user_preferences_repository: IUserPreferenceRepository) -> CompassExperience:
    """
    Decide which experience the user gets, persist it the first time, and tag the request with it.

    :param user_id: The user making the request.
    :param experiments: The user's experiments, already loaded from their preferences.
    :param requested: The variant the frontend got from Remote Config, if any.
    :param user_preferences_repository: Used to persist the variant the first time.
    :return: The stored variant if there is one, else the requested one, else classic.
    """
    experience = _stored_compass_experience(experiments)
    if experience is None and requested is not None:
        experience = requested
        try:
            await user_preferences_repository.set_experiment_by_user_id(
                user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, experience.value)
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: we will try again on the next message
            logger.warning("Failed to store the compass experience for the user: %s", e)

    experience = experience or CompassExperience.CLASSIC
    compass_experience_ctx_var.set(experience.value)
    sentry_sdk.set_tag(COMPASS_EXPERIENCE_EXPERIMENT_KEY, experience.value)
    return experience
