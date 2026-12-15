import contextvars
from collections.abc import Mapping
from types import MappingProxyType
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    # imported for the type hints only: both modules import this one
    from app.channels.observability import ChannelOperation
    from app.channels.types import Channel

# Define a context variable to store the session_id, which will be used to correlate log messages
# every conversation with a user will have a unique session_id
session_id_ctx_var = contextvars.ContextVar("session_id", default=":none:")

# Define a context variable to store the user_id, which will be used to correlate log messages
# every user will have a unique user_id
user_id_ctx_var = contextvars.ContextVar("user_id", default=":none:")

# Client ID is a unique identifier for the device or client (browser) using our application.
# Client ID is optional, so we set a default value of None
client_id_ctx_var = contextvars.ContextVar("client_id", default=None)

# The language the user is speaking.
user_language_ctx_var = contextvars.ContextVar("user_language")

# Correlation ID for request tracing (generated per HTTP request)
correlation_id_ctx_var = contextvars.ContextVar("correlation_id", default=":none:")

# Turn index within a conversation session (increments with each user message)
turn_index_ctx_var = contextvars.ContextVar("turn_index", default=-1)

# Current agent type handling the request
agent_type_ctx_var = contextvars.ContextVar("agent_type", default=":none:")

# Current conversation phase
phase_ctx_var = contextvars.ContextVar("phase", default=":none:")

# The Compass Connect suite area (module) the current work belongs to.
# Holds the *value* of an app.observability.TraceModule, e.g. "Build your Profile".
# Set at the service entry points and used to group LLM traces by module.
module_ctx_var = contextvars.ContextVar("module", default=":none:")

# The area within the module the current work belongs to, e.g. "Preference Elicitation" for a
# Build Your Profile turn or "CV Development" for a Career Readiness one.
# Set at the service entry points and used to group LLM traces one level below the module.
sub_module_ctx_var = contextvars.ContextVar("sub_module", default=":none:")

# The RCT treatment group the current user is assigned to ("T1", "T2", ...), read from
# `user_preferences.experiments.treatment_group`. Set by the routes that open a trace, and used to
# tag LLM traces so they can be split by treatment group.
treatment_group_ctx_var = contextvars.ContextVar("treatment_group", default=":none:")

# The arms of the A/B tests the current user (or session) takes part in, A/B test key to arm. Bound once per request by
# `app.ab_testing.request_context.bind_ab_tests`, and used to tag LLM traces and metric events. Read-only: rebind it,
# never change it in place.
ab_tests_ctx_var = contextvars.ContextVar[Mapping[str, str]]("ab_tests", default=MappingProxyType({}))

# LLM call duration in milliseconds (for current operation)
llm_call_duration_ms_ctx_var = contextvars.ContextVar(
    "llm_call_duration_ms", default=-1
)

# User profile context for prompt injection (formatted string from plain personal data)
# This context is injected into all conversation prompts so the LLM can have context about the user it is helping
user_profile_context_var = contextvars.ContextVar[Optional[str]](
    "user_profile_context", default=None
)

# The channel the current work comes from, e.g. Channel.TELEGRAM.
# None for the web app. Set by the channels service and the chat bots, and used to tag metric events and Sentry events.
channel_ctx_var = contextvars.ContextVar[Optional["Channel"]]("channel", default=None)

# What a channel is doing, e.g. ChannelOperation.CONVERSATION_MESSAGE.
channel_operation_ctx_var = contextvars.ContextVar[Optional["ChannelOperation"]]("channel_operation", default=None)
