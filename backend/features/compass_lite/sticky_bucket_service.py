"""
Keeps users in the bucket they were first assigned (GrowthBook "sticky bucketing"), in the application database.

Without it, GrowthBook re-computes the bucket from the user id on every request, so changing the variant shares
would move users who were already assigned.
"""

from typing import Any, Final

from motor.motor_asyncio import AsyncIOMotorDatabase
from growthbook import AbstractAsyncStickyBucketService
from pydantic import BaseModel, ConfigDict, Field

STICKY_BUCKETS_COLLECTION: Final[str] = "experiment_sticky_buckets"


class StickyBucketDocument(BaseModel):
    """
    One GrowthBook sticky bucket document: the buckets assigned to one user (or session) id.
    Stored in snake_case, handed to GrowthBook in its camelCase shape.
    """

    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)

    attribute_name: str = Field(alias="attributeName")
    """The hashed attribute, e.g. "user_id"."""

    attribute_value: str = Field(alias="attributeValue")
    """Its value, e.g. the user id."""

    assignments: dict[str, str]
    """Experiment key and bucket version to the assigned bucket, e.g. {"compass_experience__0": "CLASSIC"}."""

    def to_growthbook(self) -> dict[str, Any]:
        """The document in the shape GrowthBook reads."""
        return self.model_dump(by_alias=True)

    def to_mongo(self) -> dict[str, Any]:
        """The document in the shape it is stored in."""
        return self.model_dump(by_alias=False)


class MongoStickyBucketService(AbstractAsyncStickyBucketService):
    """GrowthBook's async sticky bucket store, backed by a Mongo collection keyed by attribute name and value."""

    def __init__(self, db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
        self._collection = db.get_collection(STICKY_BUCKETS_COLLECTION)

    # The parameter names are GrowthBook's, so they stay camelCase.
    async def get_assignments(self, attributeName: str, attributeValue: str) -> dict[str, Any] | None:  # pylint: disable=invalid-name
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
        document = StickyBucketDocument.model_validate(doc)
        await self._collection.update_one(
            {"_id": self.get_key(document.attribute_name, document.attribute_value)},
            {"$set": document.to_mongo()},
            upsert=True)
