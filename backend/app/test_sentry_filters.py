import sys
from typing import Optional

import pytest
from fastapi import HTTPException

from app.sentry_filters import CLIENT_ERROR_STATUS_CODES, SENTRY_NOISE_FILTERS, find_matching_noise_filter


def _hint_for(exception: Optional[BaseException]) -> dict:
    hint: dict = {}
    if exception is not None:
        try:
            raise exception
        except BaseException:  # pylint: disable=broad-except
            hint["exc_info"] = sys.exc_info()
    return hint


def test_every_filter_has_a_unique_category_and_a_reason():
    # GIVEN the registered noise filters
    given_filters = SENTRY_NOISE_FILTERS

    # WHEN collecting their categories
    actual_categories = [f.category for f in given_filters]

    # THEN the categories are unique
    assert len(set(actual_categories)) == len(actual_categories)
    # AND every filter explains why it suppresses events
    assert all(f.reason for f in given_filters)


@pytest.mark.parametrize("given_status_code", sorted(CLIENT_ERROR_STATUS_CODES))
def test_client_http_exception_is_filtered(given_status_code: int):
    # GIVEN an HTTPException with a status caused by the client, e.g. logged with logger.exception before being re-raised
    given_exception = HTTPException(status_code=given_status_code, detail="user not found")

    # WHEN finding the matching filter
    actual_filter = find_matching_noise_filter({}, _hint_for(given_exception))

    # THEN the event is suppressed as a client HTTP exception
    assert actual_filter is not None
    assert actual_filter.category == "client-http-exception"


@pytest.mark.parametrize("given_status_code", [403, 405, 422, 500, 502, 503])
def test_defect_http_exception_is_not_filtered(given_status_code: int):
    # GIVEN an HTTPException with a status that can point at a defect (403, 422, other 4xx) or a server failure (5xx)
    given_exception = HTTPException(status_code=given_status_code, detail="Oops! something went wrong")

    # WHEN finding the matching filter
    actual_filter = find_matching_noise_filter({}, _hint_for(given_exception))

    # THEN the event is still sent
    assert actual_filter is None


def test_unhandled_exception_is_not_filtered():
    # GIVEN an unexpected exception raised by our code
    given_exception = TypeError("unexpected keyword argument 'connection_type'")

    # WHEN finding the matching filter
    actual_filter = find_matching_noise_filter({}, _hint_for(given_exception))

    # THEN the event is still sent
    assert actual_filter is None


@pytest.mark.parametrize("given_hint", [None, {}, {"exc_info": (None, None, None)}])
def test_event_without_exception_is_not_filtered(given_hint):
    # GIVEN an event that carries no exception, e.g. a logged error message
    given_event = {"message": "Application startup failed. Exiting."}

    # WHEN finding the matching filter
    actual_filter = find_matching_noise_filter(given_event, given_hint)

    # THEN the event is still sent
    assert actual_filter is None
