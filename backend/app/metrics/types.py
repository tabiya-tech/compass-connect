from datetime import datetime, timezone
from enum import Enum
from typing import Literal, final, Any, Optional

from pydantic import BaseModel, Field, model_validator

from .common import hash_metric_value
from app.app_config import get_application_config
from app.channels.types import Channel
from app.context_vars import ab_tests_ctx_var, channel_ctx_var
from app.conversations.reactions.types import ReactionKind, DislikeReason
from app.metrics.constants import EventType
from common_libs.time_utilities import get_now


class AbstractCompassMetricEvent(BaseModel):
    """
    Abstract base class for a metric event. It is not meant to be instantiated directly.
    """

    # using the __new__ method to prevent instantiation of the abstract class before the __init__ method is called
    # this is used in lieu of extending the ABC class since multiple inheritance is not working properly with ABCs
    # and allows instance creation
    def __new__(cls, *args, **kwargs):
        if cls is AbstractCompassMetricEvent:
            raise TypeError(f"{cls.__name__} is an abstract class and cannot be instantiated directly")
        return super().__new__(cls)

    environment_name: str = Field(default_factory=lambda: get_application_config().environment_name)
    """
    environment_name - the name of the environment the event was recorded in
    """

    version: str = Field(default_factory=lambda: get_application_config().version_info.to_version_string())
    """
    version - the version of the application the event was recorded in
    """

    event_type: EventType
    """
    event_type - the type of the metric event
    """

    timestamp: datetime = Field(default_factory=get_now)
    """
    timestamp - the timestamp of the event
    """

    channel: str = Field(default_factory=lambda: (channel_ctx_var.get() or Channel.WEB_APP).value)
    """
    channel - where the event comes from: "web-app", or the chat bot, e.g. "telegram".
    Taken from the context the channels set (see app.channels.observability.set_channel_context), the web app otherwise.
    """

    ab_tests: dict[str, str] = Field(default_factory=lambda: dict(ab_tests_ctx_var.get()))
    """
    ab_tests - the arms of the A/B tests the user takes part in, A/B test key to arm, so events can be split by arm.
    Taken from the context the request binds (see app.ab_testing.request_context.bind_ab_tests), empty otherwise.
    """

    class Config:
        extra = "forbid"


class AbstractUserAccountEvent(AbstractCompassMetricEvent):
    """
    Abstract base class for a metric event representing a user account event. It is not meant to be instantiated directly.
    """

    # using the __new__ method to prevent instantiation of the abstract class before the __init__ method is called
    # this is used in lieu of extending the ABC class since multiple inheritance is not working properly with ABCs
    # and allows instance creation
    def __new__(cls, *args, **kwargs):
        if cls is AbstractUserAccountEvent:
            raise TypeError(f"{cls.__name__} is an abstract class and cannot be instantiated directly")
        return super().__new__(cls)

    user_id: str | None = None
    """
    user_id - the actual user_id of the user, kept for use downstream and should be deleted before saving
    """
    anonymized_user_id: str
    """
    anonymized_user_id - a hex representation of the md5 hash of the user_id for the user whose request triggered the event
    """
    relevant_experiments: dict[str, str] = Field(default_factory=dict)
    """
    relevant_experiments - a dictionary mapping experiment IDs to their corresponding groups,
    will be empty for frontend events until the service populates the field with values from user preferences
    """

    anonymized_client_id: str | None = None
    """
    The anonymized client ID (device ID) of the user, used for tracking purposes.
    """

    # using a model_validator instead of an __init__ to obfuscate user_id without needing to pass extra fields to the parent constructor
    # because the __init__ method of the parent class would be called before the __init__ method of the child class
    # and the parent class doesn't know about the user_id field
    @model_validator(mode="before")
    def validator(cls, values):
        if 'user_id' in values:
            values['anonymized_user_id'] = hash_metric_value(values['user_id'])
        if 'relevant_experiments' in values and values['relevant_experiments'] is None:
            values['relevant_experiments'] = {}

        # anonymize client_id if it exists, otherwise set it to None.
        if 'client_id' in values:
            if values['client_id'] is not None:
                values['anonymized_client_id'] = hash_metric_value(values['client_id'])
            else:
                values['anonymized_client_id'] = None

            del values['client_id'] # remove the client_id field as it is not needed in the event

        return values

    class Config:
        extra = "forbid"


@final
class UserAccountCreatedEvent(AbstractUserAccountEvent):
    """
    A metric event representing a user account creation.
    """
    def __init__(self, *, user_id: str, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.USER_ACCOUNT_CREATED,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


@final
class SectorEngagementEvent(AbstractUserAccountEvent):
    """
    A metric event representing a user engaging with a specific sector
    in the career explorer module.
    """
    sector_name: str
    is_priority: bool

    def __init__(
        self,
        *,
        user_id: str,
        sector_name: str,
        is_priority: bool,
        client_id: str | None = None,
        relevant_experiments: dict[str, str] | None = None,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.SECTOR_ENGAGEMENT,
            sector_name=sector_name,
            is_priority=is_priority,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


@final
class JobMatchesGeneratedEvent(AbstractUserAccountEvent):
    """
    A metric event representing the matching service returning at least one job match for a user.

    Emitted from GET /jobs/matched only when the response carries matches, so the count of
    these events is the count of profiles that have ever been matched to a job.
    """
    matches_count: int
    """
    matches_count - how many matches were returned by the most recent matching run for this user
    """

    def __init__(
        self,
        *,
        user_id: str,
        matches_count: int,
        client_id: str | None = None,
        relevant_experiments: dict[str, str] | None = None,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.JOB_MATCHES_GENERATED,
            matches_count=matches_count,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


@final
class BotUserAccountCreatedEvent(AbstractUserAccountEvent):
    """
    A metric event representing the creation of the anonymous Compass user of a chat bot user (e.g. on Telegram).

    The account also counts in USER_ACCOUNT_CREATED, with the same channel: this event counts the bot accounts alone.
    """

    def __init__(self, *, user_id: str, channel: Channel, client_id: str | None = None,
                 relevant_experiments: dict[str, str] | None = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            channel=channel.value,
            event_type=EventType.BOT_USER_ACCOUNT_CREATED,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


@final
class BotConversationInitializedEvent(AbstractUserAccountEvent):
    """
    A metric event representing a chat bot user opening the bot (e.g. /start on Telegram) and getting the welcome
    message of their conversation.
    """
    is_new_user: bool
    """
    is_new_user - whether the Compass user of the bot user was created by this initialization
    """

    def __init__(self, *, user_id: str, channel: Channel, is_new_user: bool, client_id: str | None = None,
                 relevant_experiments: dict[str, str] | None = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            channel=channel.value,
            event_type=EventType.BOT_CONVERSATION_INITIALIZED,
            is_new_user=is_new_user,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


class BotRegistrationStatus(str, Enum):
    """
    The outcome of a chat bot registering itself with its channel (e.g. the Telegram webhook) when it starts.
    """
    REGISTERED = "registered"
    """the webhook or the commands were registered again"""
    UNCHANGED = "unchanged"
    """the channel already had them"""
    FAILED = "failed"
    """the channel could not be reached"""


@final
class BotInitializedEvent(AbstractCompassMetricEvent):
    """
    A metric event representing a chat bot starting with the backend, and registering itself with its channel (e.g.
    the Telegram webhook). Not about a user.
    """
    registration_status: BotRegistrationStatus
    """
    registration_status - whether the bot registered itself with its channel again, found it unchanged, or failed
    """

    def __init__(self, *, channel: Channel, registration_status: BotRegistrationStatus):
        super().__init__(
            channel=channel.value,
            event_type=EventType.BOT_INITIALIZED,
            registration_status=registration_status,
        )

    class Config:
        extra = "forbid"


class ABTestExposureEvent(AbstractUserAccountEvent):
    """
    A user (or session) taking part in an A/B test for the first time, in the arm they got: the start of their exposure
    to the arm, for the A/B test's analysis.

    Recorded on every assignment, but stored once per user (or session) per A/B test and bucket version: the repository
    keeps the first one (see MetricsRepository.record_event).
    """
    ab_test_key: str
    arm: str
    bucket_version: int
    """
    bucket_version - raising it assigns everyone again, so each bucket version has its own exposures
    """
    unit: Literal["user", "session"]
    """
    unit - what the arm is assigned to: the user, or each of their sessions
    """
    anonymized_session_id: str | None = None
    """
    anonymized_session_id - the md5 hash of the session id, for A/B tests whose unit is the session. None otherwise
    """

    def __init__(self, *, user_id: str, ab_test_key: str, arm: str, bucket_version: int,
                 unit: Literal["user", "session"], session_id: int | None):
        super().__init__(
            user_id=user_id,
            event_type=EventType.AB_TEST_EXPOSURE,
            ab_test_key=ab_test_key,
            arm=arm,
            bucket_version=bucket_version,
            unit=unit,
            anonymized_session_id=hash_metric_value(str(session_id)) if session_id is not None else None,
        )

    class Config:
        extra = "forbid"


class AbstractConversationEvent(AbstractUserAccountEvent):
    """
    Abstract base class for a metric event representing a conversation event. It is not meant to be instantiated directly.
    """

    # using the __new__ method to prevent instantiation of the abstract class before the __init__ method is called
    # this is used in lieu of extending the ABC class since multiple inheritance is not working properly with ABCs
    # and allows instance creation
    def __new__(cls, *args, **kwargs):
        if cls is AbstractConversationEvent:
            raise TypeError(f"{cls.__name__} is an abstract class and cannot be instantiated directly")
        return super().__new__(cls)

    session_id: int
    """
    session_id - the actual session_id of the session, kept for use downstream and should be deleted before saving
    """
    anonymized_session_id: str
    """
    anonymized_session_id - a hex representation of the md5 hash of the session_id for the session that triggered the event
    """

    # using a model_validator instead of an __init__ to obfuscate session_id without needing to pass extra fields to the parent constructor
    # because the __init__ method of the parent class would be called before the __init__ method of the child class
    # and the parent class doesn't know about the session_id field
    @model_validator(mode="before")
    def obfuscate_session_id(cls, values):
        if 'session_id' in values:
            values['anonymized_session_id'] = hash_metric_value(str(values['session_id']))
        return values

    class Config:
        extra = "forbid"


# INTRO: The agent director is in the intro phase.
# COUNSELING: The agent director is in the counseling phase.
# CHECKOUT: The agent director is in the checkout phase.
# ENDED: The agent director has ended the conversation.
# COLLECT_EXPERIENCES: The user is being prompted to collect experiences.
# DIVE_IN: The user has entered the exploration phase for an experience.
# EXPERIENCE_EXPLORED: An experience has entered the PROCESSED phase and has top skills.
ConversationPhaseLiteral = Literal[
    "INTRO", "COUNSELING", "CHECKOUT", "ENDED", "COLLECT_EXPERIENCES", "DIVE_IN", "UNKNOWN"]


class ConversationPhaseEvent(AbstractConversationEvent):
    """
    A metric event representing a change in the phase of a conversation
    """
    phase: ConversationPhaseLiteral
    """
    phase - the phase of the conversation
    """

    def __init__(self, *, user_id: str, session_id: int, phase: ConversationPhaseLiteral, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.CONVERSATION_PHASE,
            phase=phase,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class ExperienceDiscoveredEvent(AbstractConversationEvent):
    """
    A metric event representing the number of experiences discovered by a user
    """
    experience_count: int
    """
    experience_count - the number of experiences discovered by a user
    """
    experiences_by_work_type: dict[str, int]
    """
    experiences_by_work_type - a dictionary mapping {work types : the number of experiences discovered for each type }
    """

    def __init__(self, *, user_id: str, session_id: int, experience_count: int, experiences_by_work_type: dict[str, int], client_id: str | None = None, relevant_experiments: dict[str, str] = None, timestamp: str | None = None):
        # construct a dict with a timestamp field only if the timestamp is provided
        # we do this to avoid having to pass None to the super constructor
        timestamp_argument = dict(timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc)) if timestamp else {}
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.EXPERIENCE_DISCOVERED,
            experience_count=experience_count,
            experiences_by_work_type=experiences_by_work_type,
            relevant_experiments=relevant_experiments or {},
            **timestamp_argument
        )

    class Config:
        extra = "forbid"


class ExperienceExploredEvent(AbstractConversationEvent):
    """
    A metric event representing the number of experiences explored by a user
    """
    experience_count: int
    """
    experience_count - the number of experiences explored by a user
    """

    experiences_by_work_type: dict[str, int]
    """
    experiences_by_work_type - a dictionary mapping {work types : the number of experiences explored for each type }
    """

    def __init__(self,
                 *,
                 user_id: str,
                 session_id: int,
                 experience_count: int,
                 experiences_by_work_type: dict[str, int],
                 client_id: str | None = None,
                 relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.EXPERIENCE_EXPLORED,
            experience_count=experience_count,
            experiences_by_work_type=experiences_by_work_type,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


FeedbackTypeLiteral = Literal["NPS", "CSAT", "CES"]


class FeedbackProvidedEvent(AbstractConversationEvent):
    """
    A metric event representing the provision of feedback by a user
    """

    def __init__(self, *, user_id: str, session_id: int, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.FEEDBACK_PROVIDED,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class FeedbackRatingValueEvent(AbstractConversationEvent):
    """
    A metric event representing the update of a feedback rating value
    """

    feedback_type: FeedbackTypeLiteral
    """
    feedback_type - the type of the feedback score
    """

    value: int
    """
    value - the value of the feedback used to calculate the score.
        - For NPS, the value is -1, 0, or 1  for Detractor, Passive, Promoter respectively. In a 1-5 scale 1,2,3 are detractors, 4 passive, 5 promoter.
        - For CSAT, the value is 0 or 1, with 1 being the of respondents who select the highest 2 options on a 1–5 satisfaction scale and 0 being the rest.
        - For CES, the value is 0 or 1, with 1 being the of respondents who select the highest 2 options on a 1–5 ease scale and 0 being the rest.
    """

    def __init__(self, *, user_id: str, session_id: int, feedback_type: FeedbackTypeLiteral, value: int, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.FEEDBACK_RATING_VALUE,
            feedback_type=feedback_type,
            value=value,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class ConversationTurnEvent(AbstractConversationEvent):
    """
    A metric event representing the counts of user and compass turns in a conversation
    """
    compass_message_count: int
    user_message_count: int

    def __init__(self, *, user_id: str, session_id: int, compass_message_count: int, user_message_count: int, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.CONVERSATION_TURN,
            compass_message_count=compass_message_count,
            user_message_count=user_message_count,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class MessageReactionCreatedEvent(AbstractConversationEvent):
    """
    A metric event representing the creation of a reaction to a message
    """

    message_id: str
    """
    message_id - the id of the message, required as newer events should overwrite previous reactions
    """

    kind: str
    """
    kind - the kind of the reaction
    """

    reasons: list[str]
    """
    reasons - the reasons for the reaction
    """

    def __init__(self, *, user_id: str, session_id: int, message_id: str, kind: ReactionKind,
                 reasons: list[DislikeReason], client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.MESSAGE_REACTION_CREATED,
            message_id=message_id,
            kind=kind.name,
            reasons=[reason.name for reason in reasons],
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


ActionLiteral = Literal["EDITED", "DELETED", "ADDED", "RESTORED"]
EntityTypeLiteral = Literal["SKILL", "EXPERIENCE"]

class ExperienceEntityChangedEvent(AbstractConversationEvent):
    """
    Base metric event representing changes to experience-related entities
    (skills or experiences).
    """

    action: ActionLiteral
    """
    action - the type of change performed
    """

    entity_type: EntityTypeLiteral
    """
    entity_type - the type of entity being changed
    """

    work_type: Optional[str] = None
    """
    work_type - the category/type of work associated with the entity
    """

    def __init__(
            self,
            *,
            user_id: str,
            client_id: str | None = None,
            session_id: int,
            event_type: EventType,
            action: ActionLiteral,
            entity_type: EntityTypeLiteral,
            work_type: Optional[str] = None,
            relevant_experiments: dict[str, str] | None = None,
            **kwargs: Any,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=event_type,
            action=action,
            entity_type=entity_type,
            work_type=work_type,
            relevant_experiments=relevant_experiments or {},
            **kwargs,
        )

    class Config:
        extra = "forbid"


class ExperienceChangedEvent(ExperienceEntityChangedEvent):
    """
    Event representing a change to an EXPERIENCE entity.
    """

    edited_fields: Optional[list[str]] = None
    """
    edited_fields - list of field names that were modified
    """

    def __init__(
            self,
            *,
            user_id: str,
            client_id: str | None = None,
            session_id: int,
            action: ActionLiteral,
            work_type: str,
            edited_fields: Optional[list[str]] = None,
            relevant_experiments: dict[str, str] | None = None,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.EXPERIENCE_ENTITY_CHANGED,
            action=action,
            entity_type="EXPERIENCE",
            work_type=work_type,
            edited_fields=edited_fields,
            relevant_experiments=relevant_experiments,
        )

    class Config:
        extra = "forbid"


class SkillChangedEvent(ExperienceEntityChangedEvent):
    """
    Event representing a change to a SKILL entity.
    """

    uuids: list[str]
    """
    uuids - unique identifiers for the changed skills
    """

    def __init__(
            self,
            *,
            user_id: str,
            client_id: str | None = None,
            session_id: int,
            uuids: list[str],
            action: ActionLiteral,
            work_type: Optional[str] = None,
            relevant_experiments: dict[str, str] | None = None,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.EXPERIENCE_ENTITY_CHANGED,
            uuids=uuids,
            action=action,
            entity_type="SKILL",
            work_type=work_type,
            relevant_experiments=relevant_experiments or {},
        )

    class Config:
        extra = "forbid"


"""
------- Frontend only metrics -------
"""


class VerifyEmailPageViewedEvent(AbstractCompassMetricEvent):
    """
    A Frontend only metric event representing a user landing on the verify email page after registration.
    No user_id is available at this point since the user has been logged out.
    """

    def __init__(self, *, timestamp: str, client_id: str | None = None):
        timestamp_argument = dict(timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc)) if timestamp else {}
        super().__init__(
            event_type=EventType.VERIFY_EMAIL_PAGE_VIEWED,
            **timestamp_argument
        )

    class Config:
        extra = "forbid"

CVFormatLiteral = Literal["PDF", "DOCX"]


class CVDownloadedEvent(AbstractConversationEvent):
    """
    A Frontend only metric event representing the download of a CV
    """
    cv_format: CVFormatLiteral
    """
    format - the format of the CV
    """

    def __init__(self, *, user_id: str, session_id: int, cv_format: CVFormatLiteral, timestamp: str, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            session_id=session_id,
            event_type=EventType.CV_DOWNLOADED,
            cv_format=cv_format,
            timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc),
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class DemographicsEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing the demographics of a user
    """
    age: str
    """
    age - the age of the user
    """
    gender: str
    """
    gender - the gender of the user
    """
    education: str
    """
    education - the education of the user
    """
    employment_status: str
    """
    employment_status - the employment status of the user
    """

    def __init__(self, *, user_id: str, age: int, gender: str, education: str, employment_status: str, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.DEMOGRAPHICS,
            age=age,
            gender=gender,
            education=education,
            employment_status=employment_status,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class UserLocationEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing the location of a user
    """
    coordinates: tuple[float, float]
    """
    coordinates - the coordinates of the user
    """

    def __init__(self, *, user_id: str, coordinates: tuple[float, float], timestamp: str, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.USER_LOCATION,
            coordinates=coordinates,
            timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc),
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class DeviceSpecificationEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing the device specification of a user
    """
    device_type: str
    """
    device_type - the type of device the user is using, laptop, desktop, tablet, mobile...
    """
    os_type: str
    """
    os _type- the operating system of the device the user is using
    """
    browser_type: str
    """
    browser_type - the browser the user is using
    """
    browser_version: str
    """
    browser_version - the version of the browser the user is using
    """
    user_agent: str
    """
    str - the user agent of the browser the user is using
    """

    def __init__(self, *, user_id: str, device_type: str, os_type: str, browser_type: str, timestamp: str,
                 browser_version: str, user_agent: str, client_id: str | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.DEVICE_SPECIFICATION,
            device_type=device_type,
            os_type=os_type,
            browser_type=browser_type,
            browser_version=browser_version,
            user_agent=user_agent,
            timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc),
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class UIInteractionEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing UI interactions by a user
    """
    element_id: str
    """
    element_id: a unique id for the element the interaction was performed on
    """
    actions: list[str]
    """
    action: any arbitrary actions on an element. Could be ["clicked", "seen"] or ["seen_twice"] or ["swiped"]
    """
    details: dict[str, Any] = Field(default_factory=dict)
    """
    details: any additional details about the interaction
    """

    def __init__(
        self,
        *,
        user_id: str,
        element_id: str,
        actions: list[str],
        timestamp: str,
        client_id: str | None = None,
        relevant_experiments: dict[str, str] = None,
        details: dict[str, Any] | None = None
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.UI_INTERACTION,
            element_id=element_id,
            actions=actions,
            timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc),
            relevant_experiments=relevant_experiments or {},
            details=details or {}
        )

    class Config:
        extra = "forbid"


class NetworkInformationEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing the network information of a user
    """
    effective_connection_type: str
    """
    effective_connection_type - the network classification of the user's connection: 2g, 3g, 4g, 5g...
    """
    connection_type: int | None
    """
    connection_type - the type of network connection: 0 for unknown, 1 for ethernet, 2 for wifi, 3 for cellular, 4 for none, 5 for other
    """

    def __init__(self, *, user_id: str, effective_connection_type: str, client_id: str | None = None, connection_type: int | None = None, relevant_experiments: dict[str, str] = None):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.NETWORK_INFORMATION,
            effective_connection_type=effective_connection_type,
            connection_type=connection_type,
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"


class JobViewedEvent(AbstractUserAccountEvent):
    """
    A Frontend only metric event representing a user opening a single job listing.

    One document is kept per (user, job): re-opening the same listing bumps `view_count`
    rather than adding a row, so "jobs viewed per user" counts distinct listings, not clicks.
    """
    job_id: str
    """
    job_id - the uuid of the job listing that was opened
    """

    def __init__(
        self,
        *,
        user_id: str,
        job_id: str,
        timestamp: str,
        client_id: str | None = None,
        relevant_experiments: dict[str, str] = None,
    ):
        super().__init__(
            user_id=user_id,
            client_id=client_id,
            event_type=EventType.JOB_VIEWED,
            job_id=job_id,
            timestamp=datetime.fromisoformat(timestamp).astimezone(timezone.utc),
            relevant_experiments=relevant_experiments or {}
        )

    class Config:
        extra = "forbid"
