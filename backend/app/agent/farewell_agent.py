from textwrap import dedent

from app.agent.agent_types import AgentType, AgentInput, AgentOutput
from app.agent.prompt_template.locale_style import get_language_style
from app.agent.simple_llm_agent.prompt_response_template import get_response_instructions, \
    get_conversation_finish_instructions
from app.agent.simple_llm_agent.simple_llm_agent import SimpleLLMAgent
from app.conversation_memory.conversation_memory_types import ConversationContext


class FarewellAgent(SimpleLLMAgent):
    """
    Agent that farewells the user and provides a response based on the task
    """

    def set_closing_message(self, closing_message: str | None) -> None:
        """
        Set the message to farewell the person with, instead of composing one.

        A session that runs a conversation flow closes with the flow's own closing message, which the harness
        has already composed from the flow's YAML. None, the default, composes a farewell with the LLM.

        :param closing_message: The message to send, or None to compose one.
        """
        self._closing_message = closing_message

    async def execute(self, user_input: AgentInput, context: ConversationContext) -> AgentOutput:
        if self._closing_message:
            return AgentOutput(message_for_user=self._closing_message,
                               finished=True,
                               agent_type=self.agent_type,
                               agent_response_time_in_sec=0,
                               llm_stats=[])
        return await super().execute(user_input, context)

    def __init__(self):
        # Define the response part of the prompt with some example responses
        response_part = get_response_instructions()

        finish_instructions = get_conversation_finish_instructions(dedent("""Once you have completed your task"""))

        system_instructions_template = dedent("""\
            Your task is to thank me for participating in the skill exploration session, and say goodbye.
            Be friendly and farewell me with a positive and supportive message that captures the bigger picture of my working experiences from our conversation
           
            {language_style}
                                                          
            Do not summarize my skills
            Do not ask any questions.
            Do not make things up.
            Do not explore skills further. 
            Do not make any other suggestions.
            Do not format or style your response.
            There aren't any follow-up steps.
            If I ask a question, respond each time with a concise but different variation of:
                "Sorry, I don't know how to help you with that."
            Ensure the total response does not exceed 100 words.          
            
            {response_part}
            
            {finish_instructions}
            """)

        system_instructions = system_instructions_template.format(response_part=response_part,
                                                                  language_style=get_language_style(with_locale=False, for_json_output=True),
                                                                  finish_instructions=finish_instructions)
        super().__init__(agent_type=AgentType.FAREWELL_AGENT,
                         system_instructions=system_instructions)
        self._closing_message: str | None = None
