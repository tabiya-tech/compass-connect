# pylint: disable=missing-function-docstring  # test names describe each test
"""Tests for the farewell agent's closing message, which a conversation flow hands it."""
from unittest.mock import AsyncMock

import pytest

from app.agent import farewell_agent as farewell_agent_module
from app.agent.agent_types import AgentInput, AgentOutput, AgentType
from app.agent.farewell_agent import FarewellAgent
from app.conversation_memory.conversation_memory_types import ConversationContext

A_CLOSING_MESSAGE = "Thank you for sharing all of that with me. We have a good picture of your work history now."
A_COMPOSED_FAREWELL = "Goodbye, and good luck!"


@pytest.fixture(name="given_llm_farewell")
def _given_llm_farewell(monkeypatch) -> AsyncMock:
    """The LLM farewell the agent composes when it has no closing message, replaced by a spy."""
    composed = AsyncMock(return_value=AgentOutput(message_for_user=A_COMPOSED_FAREWELL,
                                                  finished=True,
                                                  agent_type=AgentType.FAREWELL_AGENT,
                                                  agent_response_time_in_sec=0,
                                                  llm_stats=[]))
    monkeypatch.setattr(farewell_agent_module.SimpleLLMAgent, "execute", composed)
    return composed


class TestExecute:
    """Tests for which farewell the agent sends."""

    @pytest.mark.asyncio
    async def test_a_closing_message_is_sent_word_for_word_without_calling_the_llm(self, given_llm_farewell,
                                                                                setup_application_config):  # pylint: disable=unused-argument
        # GIVEN a farewell agent handed the closing message of a conversation flow
        given_agent = FarewellAgent()
        given_agent.set_closing_message(A_CLOSING_MESSAGE)

        # WHEN it runs
        actual_output = await given_agent.execute(AgentInput(message="(silence)", is_artificial=True),
                                                  ConversationContext())

        # THEN expect the closing message, word for word, and the conversation to be over
        assert actual_output.message_for_user == A_CLOSING_MESSAGE
        assert actual_output.finished is True
        assert actual_output.agent_type == AgentType.FAREWELL_AGENT

        # AND expect no LLM to have been asked for a farewell of its own
        given_llm_farewell.assert_not_called()

    @pytest.mark.asyncio
    async def test_with_no_closing_message_the_farewell_is_composed(self, given_llm_farewell,
                                                                     setup_application_config):  # pylint: disable=unused-argument
        # GIVEN a farewell agent that was handed no closing message
        given_agent = FarewellAgent()
        given_agent.set_closing_message(None)

        # WHEN it runs
        actual_output = await given_agent.execute(AgentInput(message="Bye"), ConversationContext())

        # THEN expect the farewell the LLM composed, as before conversation flows existed
        assert actual_output.message_for_user == A_COMPOSED_FAREWELL
        given_llm_farewell.assert_awaited_once()
