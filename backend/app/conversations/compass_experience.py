"""
POC: the Compass experience experiment.

On every conversation message, the `compass_lite` feature assigns the user (or session) a bucket with the GrowthBook
SDK, which keeps assigned users in their bucket. The bucket is also copied to the user's preferences under
`experiments.compass_experience`, so metric events carry it. When the feature is not enabled, everyone gets classic.

The bucket is bound to `compass_experience_ctx_var` (Langfuse tag) and set as a Sentry tag, so quality scores and
errors can be split by bucket.
"""

import logging

import sentry_sdk

from app.context_vars import compass_experience_ctx_var
from app.users.repositories import IUserPreferenceRepository
from app.users.types import Experiments
from features.compass_lite.experiment_service import get_compass_experiment_service
from features.compass_lite.types import COMPASS_EXPERIENCE_EXPERIMENT_KEY, NOT_IN_EXPERIMENT, \
    CompassExperienceAssignment

logger = logging.getLogger(__name__)


async def resolve_compass_experience(*,
                                     user_id: str,
                                     session_id: int,
                                     experiments: Experiments | None,
                                     user_preferences_repository: IUserPreferenceRepository) \
        -> CompassExperienceAssignment:
    """
    Decide which bucket the user gets, copy it to their preferences, and tag the request with it.

    :param user_id: The user making the request.
    :param session_id: The conversation session, used when the experiment assigns per session.
    :param experiments: The user's experiments, already loaded from their preferences.
    :param user_preferences_repository: Used to copy the bucket to the user's preferences.
    :return: The assigned bucket, or classic when the feature is disabled or assignment fails.
    """
    assignment = NOT_IN_EXPERIMENT
    service = get_compass_experiment_service()
    if service is not None:
        try:
            assignment = await service.assign(user_id=user_id, session_id=session_id)
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the user gets classic for this message, and we try again on the next one
            logger.warning("Failed to assign the compass experience: %s", e)

    stored_variant = (experiments or {}).get(COMPASS_EXPERIENCE_EXPERIMENT_KEY)
    if assignment.in_experiment and stored_variant != assignment.variant:
        try:
            await user_preferences_repository.set_experiment_by_user_id(
                user_id, COMPASS_EXPERIENCE_EXPERIMENT_KEY, assignment.variant)
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the bucket itself is kept by GrowthBook, only metric events miss it until the next message
            logger.warning("Failed to copy the compass experience to the user preferences: %s", e)

    compass_experience_ctx_var.set(assignment.variant)
    sentry_sdk.set_tag(COMPASS_EXPERIENCE_EXPERIMENT_KEY, assignment.variant)
    return assignment
