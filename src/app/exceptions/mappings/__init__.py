"""HTTP mappings for application exceptions, one module per API domain."""

from app.exceptions.mappings.agent_output import agent_output_exception_handler
from app.exceptions.mappings.agui import agui_exception_handler
from app.exceptions.mappings.conversations import conversation_exception_handler
from app.exceptions.mappings.inference import inference_exception_handler
from app.exceptions.mappings.knowledge import knowledge_exception_handler
from app.exceptions.mappings.mcp import mcp_exception_handler
from app.exceptions.mappings.prompts import prompt_exception_handler

__all__ = [
    "agent_output_exception_handler",
    "agui_exception_handler",
    "conversation_exception_handler",
    "inference_exception_handler",
    "knowledge_exception_handler",
    "mcp_exception_handler",
    "prompt_exception_handler",
]
