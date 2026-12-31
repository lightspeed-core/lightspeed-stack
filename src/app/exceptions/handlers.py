"""Register domain exception handlers on the FastAPI application."""

from fastapi import FastAPI

from agent.types.errors.mcp import MCPError
from agent.types.errors.output import AgentOutputError
from agui.errors import AGUIError
from app.exceptions.mappings import (
    agent_output_exception_handler,
    agui_exception_handler,
    conversation_exception_handler,
    inference_exception_handler,
    knowledge_exception_handler,
    mcp_exception_handler,
    prompt_exception_handler,
)
from conversations.display_history.errors import ConversationHistoryError
from knowledge.errors import KnowledgeError
from prompts.exceptions import PromptError
from providers.inference.errors import InferenceError


def register_application_exception_handlers(app: FastAPI) -> None:
    """Wire domain exception handlers onto the FastAPI application.

    Args:
        app: Application instance to configure.

    """
    app.add_exception_handler(
        ConversationHistoryError,
        conversation_exception_handler,
    )
    app.add_exception_handler(
        PromptError,
        prompt_exception_handler,
    )
    app.add_exception_handler(
        InferenceError,
        inference_exception_handler,
    )
    app.add_exception_handler(
        KnowledgeError,
        knowledge_exception_handler,
    )
    app.add_exception_handler(
        MCPError,
        mcp_exception_handler,
    )
    app.add_exception_handler(
        AgentOutputError,
        agent_output_exception_handler,
    )
    app.add_exception_handler(AGUIError, agui_exception_handler)
