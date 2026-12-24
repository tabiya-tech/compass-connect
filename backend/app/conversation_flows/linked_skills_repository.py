"""
The skills the frontend's link request found for a harness session, kept apart from the session's state.

A turn saves the whole :class:`~app.conversation_flows.state.ConversationFlowState`. The link request runs
alongside turns, so it never writes that state: it writes here, and whoever reads the state next (the next
turn, ``GET /experiences``) merges the rows in.

Link requests do not wait for one another. Linking is slow, so a second request often starts before the first
has finished, and one that dies must not hold up the next. Each one saves what it found over what is there, and
the last to finish wins; the linker gives the same skills for the same experience, so nothing is lost.
"""
from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict, Field

from app.server_dependencies.database_collections import Collections
from app.vector_search.esco_entities import SkillEntity

LINKED_SKILLS_TTL = timedelta(days=1)
"""
How long a row is kept. A row is normally merged and deleted on the next turn; this only cleans up the ones
nothing will merge, such as a result that arrives after the interview has ended.
"""


class LinkedSkills(BaseModel):
    """The skills found for one experience of a session, waiting to be merged into the state."""
    model_config = ConfigDict(extra="forbid")

    session_id: int
    experience_id: str
    experience_uuid: str
    """
    The ``uuid`` of the experience that was linked. Experience IDs start again at ``exp_0`` when a session is
    reset, so the ID alone cannot tell a reset session's experience from the old one.
    """
    linked_at: datetime
    """When the skills were found. The TTL index expires the row from it."""
    top_skills: list[SkillEntity] = Field(default_factory=list)
    remaining_skills: list[SkillEntity] = Field(default_factory=list)
    normalized_title: str | None = None


class ILinkedSkillsRepository(ABC):
    """Where the link request leaves the skills it found."""

    @abstractmethod
    async def save_linked(self, linked: LinkedSkills) -> None:
        """
        Save the skills found for an experience, replacing any found by an earlier request.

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
        Forget every row of a session whose interview is over, or that was reset: nothing will merge them.

        :raises Exception: if any database error occurs
        """
        raise NotImplementedError()


class LinkedSkillsRepository(ILinkedSkillsRepository):
    """:class:`ILinkedSkillsRepository` on the application database."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self._collection = db.get_collection(Collections.CONVERSATION_FLOW_LINKED_SKILLS)

    async def save_linked(self, linked: LinkedSkills) -> None:
        await self._collection.replace_one(
            {"session_id": {"$eq": linked.session_id}, "experience_id": {"$eq": linked.experience_id}},
            linked.model_dump(),
            upsert=True,
        )

    async def find_linked(self, session_id: int) -> list[LinkedSkills]:
        cursor = self._collection.find({"session_id": {"$eq": session_id}}, {"_id": False})
        return [LinkedSkills.model_validate(document) async for document in cursor]

    async def delete(self, session_id: int, experience_ids: list[str]) -> None:
        if not experience_ids:
            return
        await self._collection.delete_many({"session_id": {"$eq": session_id},
                                            "experience_id": {"$in": experience_ids}})

    async def delete_session(self, session_id: int) -> None:
        await self._collection.delete_many({"session_id": {"$eq": session_id}})
