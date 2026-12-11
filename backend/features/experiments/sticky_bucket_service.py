"""
Keeps users in the variant they were first assigned (GrowthBook "sticky bucketing"), in the application database.

Without it, GrowthBook recomputes the variant from the hashed id on every request, so changing the shares would
move users who were already assigned.
"""

import asyncio
import logging
from typing import Any, Final

from growthbook import AbstractAsyncStickyBucketService
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict, Field

STICKY_BUCKETS_COLLECTION: Final[str] = "experiment_sticky_buckets"

logger = logging.getLogger(__name__)


class StickyBucketDocument(BaseModel):
    """
    The variants assigned to one user (or session) id.
    Stored in snake_case, handed to GrowthBook in its camelCase shape.
    """

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True)

    attribute_name: str = Field(alias="attributeName")
    """The hashed attribute, e.g. "user_id"."""

    attribute_value: str = Field(alias="attributeValue")
    """Its value, e.g. the user id."""

    assignments: dict[str, str]
    """"<experiment key>__<bucket version>" to the assigned variant, e.g. {"compass_experience__0": "CLASSIC"}."""

    def to_growthbook(self) -> dict[str, Any]:
        """:return: the document in the shape GrowthBook reads."""
        return self.model_dump(by_alias=True)

    def to_mongo_update(self) -> dict[str, Any]:
        """
        :return: a `$set` that writes each assignment on its own, so a save never removes assignments another
                 backend instance stored for the same id in the meantime.
        """
        return {"attribute_name": self.attribute_name, "attribute_value": self.attribute_value,
                **{f"assignments.{key}": variant for key, variant in self.assignments.items()}}


class MongoStickyBucketService(AbstractAsyncStickyBucketService):
    """GrowthBook's async sticky bucket store, backed by a Mongo collection keyed by attribute name and value."""

    def __init__(self, db: AsyncIOMotorDatabase[dict[str, Any]],
                 retry_delays_in_seconds: tuple[float, ...] = (0.5, 1.0, 2.0)) -> None:
        """
        :param retry_delays_in_seconds: The waits between save attempts. GrowthBook saves in the background and does
            not save an assignment again once a save failed, so a failed save is retried here.
        """
        self._collection = db.get_collection(STICKY_BUCKETS_COLLECTION)
        self._retry_delays_in_seconds = retry_delays_in_seconds

    # The parameter names are GrowthBook's, so they stay camelCase.
    async def get_assignments(self, attributeName: str,  # pylint: disable=invalid-name
                              attributeValue: str) -> dict[str, Any] | None:  # pylint: disable=invalid-name
        stored = await self._collection.find_one({"_id": self.get_key(attributeName, attributeValue)}, {"_id": 0})
        return StickyBucketDocument.model_validate(stored).to_growthbook() if stored else None

    async def get_all_assignments(self, attributes: dict[str, str]) -> dict[str, dict[str, Any]]:
        """One query for all the user's attributes, instead of GrowthBook's default of one per attribute."""
        keys = [self.get_key(name, value) for name, value in attributes.items()]
        documents: dict[str, dict[str, Any]] = {}
        async for stored in self._collection.find({"_id": {"$in": keys}}):
            key = stored.pop("_id")
            documents[key] = StickyBucketDocument.model_validate(stored).to_growthbook()
        return documents

    async def save_assignments(self, doc: dict[str, Any]) -> None:
        """
        Retried on failure: GrowthBook keeps a failed assignment in memory only, so if every attempt fails, the user
        keeps their variant on this backend instance, but may get another one on other instances or after a restart.
        Saving the same assignment again is harmless.
        """
        document = StickyBucketDocument.model_validate(doc)
        key = self.get_key(document.attribute_name, document.attribute_value)
        for retry_delay in (*self._retry_delays_in_seconds, None):
            try:
                await self._collection.update_one({"_id": key}, {"$set": document.to_mongo_update()}, upsert=True)
                return
            except Exception as e:  # pylint: disable=broad-except
                if retry_delay is None:
                    logger.error("Failed to store the experiment assignments of %r, giving up: %s", key, e)
                    raise
                logger.warning("Failed to store the experiment assignments of %r, retrying in %ss: %s",
                               key, retry_delay, e)
                await asyncio.sleep(retry_delay)
