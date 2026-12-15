"""
Binds the user's A/B test arms to the current request, so the data it produces can be split by arm: LLM traces get an
`ab_test:<key>:<arm>` tag (see `common_libs.observability.tracing`), Sentry events an `ab_test.<key>` tag, and metric
events an `ab_tests` field (see `app.metrics.types.AbstractCompassMetricEvent`).

The routes that open a trace bind them once, after they know the user and the session. Only the A/B tests the user
takes part in are bound: a user outside an A/B test gets no tag for it.
"""

import logging
from datetime import datetime
from types import MappingProxyType

import sentry_sdk

from app.ab_testing.service import get_ab_testing_service
from app.ab_testing.types import ABTestAttributes, ABTestKey
from app.context_vars import ab_tests_ctx_var
from app.users.repositories import IUserPreferenceRepository

logger = logging.getLogger(__name__)

SENTRY_TAG_PREFIX = "ab_test."
"""Sentry events get an `ab_test.<A/B test key>` tag with the arm."""


def sentry_tag(ab_test_key: ABTestKey) -> str:
    """:return: the Sentry tag of the A/B test."""
    return f"{SENTRY_TAG_PREFIX}{ab_test_key}"


async def bind_ab_tests(user_id: str, session_id: int | None, signed_up_at: datetime | None) -> None:
    """
    Bind the arms of the A/B tests the user takes part in to the current request.

    Tagging must never break the request it observes: a failure is logged, and the request carries on untagged.

    :param user_id: The user making the request.
    :param session_id: The session of the request, if any. Without it, the user takes no part in session-based A/B tests.
    :param signed_up_at: When the user signed up (`user_preferences.accepted_tc`), for targeting. None if unknown.
    """
    try:
        assignments = await get_ab_testing_service().get_assignments(
            ABTestAttributes(user_id=user_id, session_id=session_id, signed_up_at=signed_up_at))
        arms = {key: assignment.arm for key, assignment in assignments.items() if assignment.in_ab_test}
        ab_tests_ctx_var.set(MappingProxyType(arms))

        scope = sentry_sdk.get_isolation_scope()
        for key, arm in arms.items():
            scope.set_tag(sentry_tag(key), arm)
    except Exception as e:  # pylint: disable=broad-except
        logger.warning("Failed to bind the A/B test arms; the request will not be tagged with them. Error: %s", e)


async def bind_ab_tests_of_user(user_id: str, session_id: int | None,
                                user_preferences_repository: IUserPreferenceRepository) -> None:
    """
    `bind_ab_tests`, for routes that have not loaded the user's preferences: looks up when the user signed up first.
    """
    try:
        preferences = await user_preferences_repository.get_user_preference_by_user_id(user_id)
    except Exception as e:  # pylint: disable=broad-except
        logger.warning("Failed to look up the user for the A/B test arms; the request will not be tagged with them. "
                       "Error: %s", e)
        return
    await bind_ab_tests(user_id, session_id, preferences.accepted_tc if preferences else None)
