"""
POC: assigns new users to an arm of the Compass Lite A/B test.

Arms are handed out from shuffled blocks (e.g. 2 lite + 2 classic in random order), so the split stays within a
block of even, also for a small number of users. The current block lives in one Mongo document, and each draw pops
one arm from it atomically, so concurrent requests never get the same slot.
"""

import logging
import random

from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field, model_validator
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.conversations.types import CompassExperience

logger = logging.getLogger(__name__)

ASSIGNMENT_COLLECTION = "compass_lite_assignment"
_BLOCK_DOCUMENT_ID = "compass_experience"
_MAX_DRAW_ATTEMPTS = 5


class CompassLiteConfig(BaseModel):
    """The `config` of the `compass_lite` entry in BACKEND_FEATURES."""

    lite_share: float = Field(default=0.5, ge=0, le=1)
    """The share of new users that get the lite arm."""

    block_size: int = Field(default=4, ge=1)
    """How many users each shuffled block covers. The split is exact at the end of every block."""

    @model_validator(mode="after")
    def _block_fits_the_share(self) -> "CompassLiteConfig":
        if self.block_size * self.lite_share != round(self.block_size * self.lite_share):
            raise ValueError("block_size * lite_share must be a whole number of users")
        return self


class CompassExperienceAssigner:
    """Hands out arms from shuffled blocks kept in the application database."""

    def __init__(self, db: AsyncIOMotorDatabase, config: CompassLiteConfig):
        self._collection = db.get_collection(ASSIGNMENT_COLLECTION)
        self._config = config

    def _new_block(self) -> list[str]:
        lite_count = round(self._config.block_size * self._config.lite_share)
        block = [CompassExperience.LITE.value] * lite_count + \
                [CompassExperience.CLASSIC.value] * (self._config.block_size - lite_count)
        random.shuffle(block)
        return block

    async def draw(self) -> CompassExperience:
        """
        Hand out the next arm of the current block, starting a new block when it is used up.
        """
        for _ in range(_MAX_DRAW_ATTEMPTS):
            # take the first arm of the block, if there is one left
            before = await self._collection.find_one_and_update(
                {"_id": _BLOCK_DOCUMENT_ID, "arms.0": {"$exists": True}},
                {"$pop": {"arms": -1}},
                return_document=ReturnDocument.BEFORE)
            if before is not None:
                return CompassExperience(before["arms"][0])

            # the block is used up (or was never created): start a new one.
            # If another request already started one, the upsert hits the existing _id, and we draw from theirs.
            try:
                await self._collection.update_one(
                    {"_id": _BLOCK_DOCUMENT_ID, "arms.0": {"$exists": False}},
                    {"$set": {"arms": self._new_block()}},
                    upsert=True)
            except DuplicateKeyError:
                pass

        # should not happen, but never block a conversation on the assignment
        logger.warning("Could not draw from the compass experience block, assigning at random")
        return CompassExperience(random.choice(self._new_block()))  # nosec B311 - not security sensitive


_assigner: CompassExperienceAssigner | None = None


def set_compass_experience_assigner(assigner: CompassExperienceAssigner | None) -> None:
    """Set by the compass_lite feature on startup, and cleared on tear down."""
    global _assigner  # pylint: disable=global-statement
    _assigner = assigner


def get_compass_experience_assigner() -> CompassExperienceAssigner | None:
    """
    :return: the assigner, or None when the compass_lite feature is not enabled (everyone stays classic).
    """
    return _assigner
