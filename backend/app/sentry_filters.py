"""
The categories of Sentry events that are known noise: expected or handled outcomes that are not a defect in our code.

This list is the single place where backend events are suppressed. To restore a category, remove its entry.
"""

from typing import Callable, Optional

from pydantic import BaseModel, ConfigDict
from sentry_sdk.types import Event, Hint
from starlette.exceptions import HTTPException as StarletteHTTPException


class SentryNoiseFilter(BaseModel):
    """A category of Sentry events that must not be sent, and why."""

    model_config = ConfigDict(frozen=True)

    category: str
    """A stable name for the category, used in tests and documentation."""

    reason: str
    """Why the category is noise, so that it can be found and judged later."""

    matches: Callable[[Event, Optional[BaseException]], bool]
    """Returns True if the event, raised for the given exception (if any), belongs to this category."""


CLIENT_ERROR_STATUS_CODES: frozenset[int] = frozenset({
    400,  # bad request, e.g. an invalid invitation code
    401,  # the session expired or the token is missing
    404,  # the resource does not exist (yet), e.g. a user without preferences
    409,  # conflict, e.g. the resource was already created
    413,  # payload too large, e.g. a CV file over the size limit
    429,  # rate limited
})
"""
Statuses that are an expected outcome of what the client did, not a defect. Same list as the frontend
(frontend-new/src/sentryFilters.ts). Other 4xx are still reported: 403 can point at broken permission logic and 422
at a schema mismatch between the frontend and the backend. Spikes in these statuses are watched as a rate in Sentry,
not as one issue per request.
"""


def _is_client_http_exception(_: Event, exception: Optional[BaseException]) -> bool:
    return isinstance(exception, StarletteHTTPException) and exception.status_code in CLIENT_ERROR_STATUS_CODES


SENTRY_NOISE_FILTERS: list[SentryNoiseFilter] = [
    SentryNoiseFilter(
        category="client-http-exception",
        reason=(
            "An HTTPException with a status in CLIENT_ERROR_STATUS_CODES is an expected answer to the client (not "
            "found, invalid input, expired session, ...). Many routes log it with logger.exception before re-raising "
            "it, which made every one a Sentry issue, e.g. 'HTTPException: user not found'. 403, 422 and server "
            "failures (5xx) are still reported."
        ),
        matches=_is_client_http_exception,
    ),
]


def _get_exception(hint: Optional[Hint]) -> Optional[BaseException]:
    exc_info = (hint or {}).get("exc_info")
    if exc_info and len(exc_info) > 1 and isinstance(exc_info[1], BaseException):
        return exc_info[1]
    return None


def find_matching_noise_filter(event: Event, hint: Optional[Hint],
                               filters: Optional[list[SentryNoiseFilter]] = None) -> Optional[SentryNoiseFilter]:
    """
    Find the noise filter that matches the event.

    :param event: The Sentry event about to be sent.
    :param hint: The Sentry hint of the event, which carries the exception (if any) under `exc_info`.
    :param filters: The filters to check, defaults to SENTRY_NOISE_FILTERS.
    :return: The matching filter, or None if the event must be sent.
    """
    exception = _get_exception(hint)
    for noise_filter in (SENTRY_NOISE_FILTERS if filters is None else filters):
        if noise_filter.matches(event, exception):
            return noise_filter
    return None
