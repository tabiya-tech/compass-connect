"""
Chooses the flow a new conversation runs. There are three modes, set only with environment variables:

1. Neither variable set (the default): the current flow (also called the legacy flow), for everyone.
2. BACKEND_CONVERSATION_FLOW_ID: that conversation flow, for everyone.
3. The `compass_experience` A/B test of BACKEND_AB_TESTS, when enabled: the flow of the user's arm.
   BACKEND_CONVERSATION_FLOW_ID is then not used.

The flow is saved with the conversation, so it is only chosen once: a change of mode never moves a conversation that
has already started.
"""

import logging
from abc import ABC, abstractmethod
from typing import Optional

from app.ab_testing.config import ABTestsConfig
from app.ab_testing.service import get_ab_testing_service
from app.ab_testing.types import ABTestAttributes, ABTestKey, ArmKey
from app.context_vars import user_id_ctx_var
from app.conversation_flows.config.loader import load_flow_bundle
from app.conversation_flows.config.schemas import FlowSpecError
from app.users.repositories import IUserPreferenceRepository

COMPASS_EXPERIENCE_AB_TEST_KEY: ABTestKey = "compass_experience"
"""The A/B test between the current flow and conversation flows."""

CLASSIC_ARM: ArmKey = "CLASSIC"
"""The arm that runs the current flow. Every other arm is the id of a conversation flow."""


def is_compass_experience_enabled(ab_tests: ABTestsConfig) -> bool:
    """:return: whether new conversations are routed by the A/B test (mode 3)."""
    ab_test = ab_tests.get(COMPASS_EXPERIENCE_AB_TEST_KEY)
    return ab_test is not None and ab_test.enabled


def validate_compass_experience_arms(ab_tests: ABTestsConfig, region_context_id: str) -> None:
    """
    Load the conversation flow of every arm, so an arm no conversation could run fails the startup. Does nothing when
    the A/B test is missing or disabled.

    :param ab_tests: The A/B tests of the deployment.
    :param region_context_id: The region context the conversation flows run with.
    :raises FlowSpecError: when an arm is neither `CLASSIC` nor the id of a valid conversation flow.
    """
    if not is_compass_experience_enabled(ab_tests):
        return
    for arm in ab_tests[COMPASS_EXPERIENCE_AB_TEST_KEY].arms:
        if arm == CLASSIC_ARM:
            continue
        try:
            load_flow_bundle(arm, region_context_id)
        except FlowSpecError as e:
            raise FlowSpecError(
                f"arm {arm!r} of the A/B test {COMPASS_EXPERIENCE_AB_TEST_KEY!r} (BACKEND_AB_TESTS) must be "
                f"{CLASSIC_ARM!r} or the id of a conversation flow that can run: {e}") from e


class IConversationFlowSelector(ABC):
    """Chooses the flow a new conversation runs."""

    @abstractmethod
    async def select_flow_id(self, session_id: int) -> Optional[str]:
        """
        Call only when creating a conversation: the ones that have started keep the flow saved with them.

        :param session_id: The session of the new conversation.
        :return: the id of the conversation flow it runs, or None for the current flow.
        """
        raise NotImplementedError


class ConversationFlowSelector(IConversationFlowSelector):
    """Chooses the flow from the settings of the deployment, and in mode 3 from the user's arm."""

    def __init__(self, *,
                 conversation_flow_id: Optional[str],
                 ab_tests: ABTestsConfig,
                 user_preferences_repository: IUserPreferenceRepository) -> None:
        """
        :param conversation_flow_id: The flow for everyone while the A/B test is off, or None for the current flow.
        :param ab_tests: The A/B tests of the deployment.
        :param user_preferences_repository: Where to look up when the user signed up, for the A/B test's targeting.
        """
        self._conversation_flow_id = conversation_flow_id
        self._is_compass_experience_enabled = is_compass_experience_enabled(ab_tests)
        self._user_preferences_repository = user_preferences_repository
        self._logger = logging.getLogger(self.__class__.__name__)

    async def select_flow_id(self, session_id: int) -> Optional[str]:
        # Checked here, because the arm does not tell: a user gets the default arm both when the A/B test is off and
        # when it does not target them.
        if not self._is_compass_experience_enabled:
            return self._conversation_flow_id
        try:
            return await self._get_flow_id_of_arm(session_id)
        except Exception as e:  # pylint: disable=broad-except
            # not fatal: the user can have their conversation, on the current flow
            self._logger.warning("Failed to get the arm of the A/B test %r, the new conversation of session %s runs "
                                 "the current flow. Error: %s", COMPASS_EXPERIENCE_AB_TEST_KEY, session_id, e)
            return None

    async def _get_flow_id_of_arm(self, session_id: int) -> Optional[str]:
        # every route that loads a conversation sets the user of the request
        user_id = user_id_ctx_var.get()
        preferences = await self._user_preferences_repository.get_user_preference_by_user_id(user_id)
        if preferences is None:
            raise ValueError(f"no user preferences found for the user {user_id}")

        assignment = await get_ab_testing_service().get_arm(
            COMPASS_EXPERIENCE_AB_TEST_KEY,
            ABTestAttributes(user_id=user_id, session_id=session_id, signed_up_at=preferences.accepted_tc),
            fallback_arm=CLASSIC_ARM)
        # Users outside the A/B test run the current flow, whatever its default arm is.
        if not assignment.in_ab_test or assignment.arm == CLASSIC_ARM:
            return None
        return assignment.arm
