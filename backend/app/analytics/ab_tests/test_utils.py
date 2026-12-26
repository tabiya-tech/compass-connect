from datetime import datetime, timezone

from app.metrics.common import hash_metric_value
from app.metrics.constants import EventType
from common_libs.time_utilities import datetime_to_mongo_date

GIVEN_AB_TEST_KEY = "welcome_message"
GIVEN_EXPOSED_AT = datetime(2027, 2, 1, 10, tzinfo=timezone.utc)


def exposure_event(  # pylint: disable=too-many-arguments
        user_id: str, arm: str, *, ab_test_key: str = GIVEN_AB_TEST_KEY, bucket_version: int = 0,
        session_id: int | None = None, at: datetime = GIVEN_EXPOSED_AT) -> dict:
    """An AB_TEST_EXPOSURE metric event, as the metrics repository stores it."""
    return {
        "event_type": EventType.AB_TEST_EXPOSURE.value,
        "ab_test_key": ab_test_key,
        "arm": arm,
        "bucket_version": bucket_version,
        "unit": "session" if session_id is not None else "user",
        "anonymized_user_id": hash_metric_value(user_id),
        "anonymized_session_id": hash_metric_value(str(session_id)) if session_id is not None else None,
        "timestamp": datetime_to_mongo_date(at),
    }
