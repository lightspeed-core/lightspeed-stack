"""Load a stored prompt reference and render it to an instruction string."""

from typing import Optional

from prompts.store import get_prompt
from prompts.template import render_template
from responses.models import ResponsePrompt


def render_prompt(prompt: Optional[ResponsePrompt]) -> Optional[str]:
    """Load a stored prompt by id and optional version, then render it.

    Parameters:
        prompt: Prompt section from a Responses (or similar) request, with
            identifier, optional version, and substitution variables. When
            omitted, nothing is rendered.

    Returns:
        The rendered instruction string, or None when prompt is omitted.

    Raises:
        PromptNotFoundError: If the prompt does not exist.
        PromptVersionNotFoundError: If the requested version does not exist.
        PromptRenderError: If required variables are missing.

    """
    if prompt is None:
        return None
    prompt_version = get_prompt(prompt.id, prompt.version)
    return render_template(prompt_version, prompt.variables or {})
