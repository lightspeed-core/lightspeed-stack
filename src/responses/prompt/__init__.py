"""Translate Responses input into agent prompts and message history."""

from responses.prompt.from_input import prompt_from_input, run_input_from_response_input
from responses.prompt.types import AgentUserPrompt, ResponsesAgentRunInput

__all__ = [
    "AgentUserPrompt",
    "ResponsesAgentRunInput",
    "prompt_from_input",
    "run_input_from_response_input",
]
