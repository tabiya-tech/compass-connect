"""
How the two LLM stages talk to a model: which model each agent runs on
(:mod:`~app.conversation_flows.llm.model_resolution`) and how one structured call is made and parsed
(:mod:`~app.conversation_flows.llm.structured_call`).

Nothing here knows about flows, topics or prompts. Both modules work the same way for every provider
the backend supports, so a flow spec never has to care which one a deployment runs.
"""
