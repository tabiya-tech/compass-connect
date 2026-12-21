"""
The skills the frontend's link request found for a harness session, kept apart from the session's state.

A turn saves the whole :class:`~app.conversation_flows.state.HarnessSessionState`. The link request runs
alongside turns, so it never writes that state: it writes here, and whoever reads the state next (the next
turn, ``GET /experiences``) merges the finished rows in. A row is also the lock that stops two link requests
from linking the same experience at once.
"""
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Literal

from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity

LinkedSkillsStatus = Literal["linking", "done"]


class LinkedSkills(BaseModel):
    """One experience of a session: being linked, or linked and waiting to be merged into the state."""
    model_config = ConfigDict(extra="forbid")

    session_id: int
    experience_id: str
    experience_uuid: str | None = None
    """
    The ``uuid`` of the experience that was linked, set with the skills. Experience IDs start again at
    ``exp_0`` when a session is reset, so the ID alone cannot tell a reset session's experience from the old one.
    """
    status: LinkedSkillsStatus
    started_at: datetime
    """When the link request claimed the experience."""
    top_skills: list[SkillEntity] = Field(default_factory=list)
    remaining_skills: list[SkillEntity] = Field(default_factory=list)
    normalized_title: str | None = None


class ILinkedSkillsRepository(ABC):
    """Where the link request leaves the skills it found."""

    @abstractmethod
    async def claim(self, session_id: int, experience_id: str, *, started_at: datetime,
                    stale_before: datetime) -> bool:
        """
        Mark the experience as being linked, unless another request is linking it or it is already linked.

        A claim older than ``stale_before`` is taken over: the request that made it died or timed out.

        :return: Whether the caller may link the experience.
        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()

    @abstractmethod
    async def save_linked(self, linked: LinkedSkills) -> bool:
        """
        Save the skills found for a claimed experience, replacing its claim.

        Only the claim ``linked.started_at`` names is replaced. A claim another request took over, or one
        deleted since (the interview closed, or the session was reset), is left alone and the skills dropped.

        :return: Whether the skills were saved.
        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()

    @abstractmethod
    async def release(self, session_id: int, experience_id: str, *, started_at: datetime) -> None:
        """
        Drop the claim on an experience whose linking failed, so it can be linked again.

        Only the claim ``started_at`` names is dropped, never one another request took over.

        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()

    @abstractmethod
    async def find_linked(self, session_id: int) -> list[LinkedSkills]:
        """
        :return: Every experience of the session that is linked and not yet merged into the state.
        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()

    @abstractmethod
    async def delete(self, session_id: int, experience_ids: list[str]) -> None:
        """
        Forget the rows of experiences whose skills are now in the saved state.

        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()

    @abstractmethod
    async def delete_session(self, session_id: int) -> None:
        """
        Forget every row of a session whose interview is over: nothing will merge them any more.

        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()


class LinkedSkillsRepository(ILinkedSkillsRepository):
    """:class:`ILinkedSkillsRepository` on the application database."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self._collection = db.get_collection(Collections.HARNESS_SESSION_LINKED_SKILLS)

    async def claim(self, session_id: int, experience_id: str, *, started_at: datetime,
                    stale_before: datetime) -> bool:
        try:
            # Matches only a stale claim. When there is none, the upsert inserts a new claim, which the unique
            # index refuses if the experience has a fresh claim or is already linked.
            await self._collection.update_one(
                {"session_id": {"$eq": session_id},
                 "experience_id": {"$eq": experience_id},
                 "status": {"$eq": "linking"},
                 "started_at": {"$lt": stale_before}},
                {"$set": {"started_at": started_at},
                 "$setOnInsert": {"top_skills": [], "remaining_skills": [], "normalized_title": None}},
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        return True

    async def save_linked(self, linked: LinkedSkills) -> bool:
        # No upsert: a claim that is gone must stay gone, or a late result would outlive the session's cleanup.
        result = await self._collection.update_one(
            self._own_claim(linked.session_id, linked.experience_id, linked.started_at),
            {"$set": {"status": "done",
                      "experience_uuid": linked.experience_uuid,
                      "top_skills": [skill.model_dump() for skill in linked.top_skills],
                      "remaining_skills": [skill.model_dump() for skill in linked.remaining_skills],
                      "normalized_title": linked.normalized_title}},
        )
        return result.modified_count == 1

    async def release(self, session_id: int, experience_id: str, *, started_at: datetime) -> None:
        await self._collection.delete_one(self._own_claim(session_id, experience_id, started_at))

    @staticmethod
    def _own_claim(session_id: int, experience_id: str, started_at: datetime) -> dict:
        """The claim a request made, and only while it still holds it."""
        return {"session_id": {"$eq": session_id},
                "experience_id": {"$eq": experience_id},
                "status": {"$eq": "linking"},
                "started_at": {"$eq": started_at}}

    async def find_linked(self, session_id: int) -> list[LinkedSkills]:
        cursor = self._collection.find({"session_id": {"$eq": session_id}, "status": {"$eq": "done"}},
                                       {"_id": False})
        return [LinkedSkills.model_validate(document) async for document in cursor]

    async def delete(self, session_id: int, experience_ids: list[str]) -> None:
        if not experience_ids:
            return
        await self._collection.delete_many({"session_id": {"$eq": session_id},
                                            "experience_id": {"$in": experience_ids}})

    async def delete_session(self, session_id: int) -> None:
        await self._collection.delete_many({"session_id": {"$eq": session_id}})
