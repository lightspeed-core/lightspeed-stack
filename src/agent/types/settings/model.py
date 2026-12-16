"""Model settings for an agent."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, Optional, cast

from pydantic_ai.profiles import ModelProfile
from pydantic_ai.settings import ModelSettings, ThinkingLevel, ToolChoice, ToolOrOutput
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import UsageLimits

from configuration import configuration
from log import get_logger
from models.api.requests import QueryRequest
from models.api.requests.responses import ResponsesRequest
from responses.models import (
    ToolChoice as ResponseToolChoice,
)
from responses.models import (
    ToolChoiceAllowedTools,
    ToolChoiceFileSearch,
    ToolChoiceFunction,
    ToolChoiceMCP,
    ToolChoiceMode,
)

ReasoningSummary = Literal["auto", "concise", "detailed"]
TextVerbosity = Literal["low", "medium", "high"]
ToolChoiceScalar = Literal["auto", "required", "none"]

# The knowledge capability exposes one function tool for file search.
_KNOWLEDGE_TOOL_NAME: Final[str] = "search_knowledge"

logger = get_logger(__name__)

THINKING_SETTINGS: Final[tuple[str, ...]] = ("thinking", "openai_reasoning_summary")
"""Settings that only mean something when the model reasons."""

ModelSettingsOrChooser = ModelSettings | Callable[[RunContext[object]], ModelSettings]


@dataclass
class AgentModelSettings:  # pylint: disable=too-many-instance-attributes
    """Generation and loop-limit options for one agent run.

    Attributes:
        max_output_tokens: Maximum tokens to generate.
        temperature: Sampling temperature.
        parallel_tool_calls: Whether parallel tool calls are allowed.
        prompt_cache_key: Provider prompt-cache key when supported.
        safety_identifier: End-user safety identifier when supported.
        thinking: Pydantic AI unified thinking or reasoning level.
        reasoning_summary: Reasoning summary mode.
        text_verbosity: Text verbosity.
        max_tool_calls: Maximum successful tool calls for the agent run.
        max_infer_iters: Maximum model requests for the agent run.
        tool_choice: Which tools the model may call. ``None`` leaves the
            provider default. ``required`` and a list of names force a tool
            on the first model request only.

    """

    max_output_tokens: Optional[int] = None
    temperature: Optional[float] = None
    parallel_tool_calls: Optional[bool] = None
    prompt_cache_key: Optional[str] = None
    safety_identifier: Optional[str] = None
    thinking: Optional[ThinkingLevel] = None
    reasoning_summary: Optional[ReasoningSummary] = None
    text_verbosity: Optional[TextVerbosity] = None
    max_tool_calls: Optional[int] = None
    max_infer_iters: Optional[int] = None
    tool_choice: Optional[ToolChoice] = None

    @classmethod
    def from_query_request(
        cls, request: QueryRequest  # pylint: disable=unused-argument
    ) -> AgentModelSettings:
        """Build model settings from a query.

        A query does not set generation or loop limits. ``request`` is
        accepted so every setting is built the same way.

        Parameters:
            request: Incoming query. Model settings do not read it.

        Returns:
            Empty model settings.

        """
        return cls()

    @classmethod
    def from_responses_request(cls, request: ResponsesRequest) -> AgentModelSettings:
        """Build model settings from a Responses request.

        Parameters:
            request: Incoming Responses request. Generation fields and loop
                limits are copied. Reasoning effort ``none`` becomes
                ``thinking=False``. ``tool_choice`` is mapped onto Pydantic
                AI's tool choice. A forcing choice is applied on the first
                model request only.

        Returns:
            Model settings extracted from the request.

        """
        max_infer_iters, max_tool_calls = _effective_inference_loop_limits(request)
        thinking: Optional[ThinkingLevel] = None
        reasoning_summary: Optional[ReasoningSummary] = None
        if request.reasoning is not None:
            if request.reasoning.effort is not None:
                thinking = (
                    False
                    if request.reasoning.effort == "none"
                    else request.reasoning.effort
                )
            reasoning_summary = request.reasoning.summary

        text_verbosity: Optional[TextVerbosity] = None
        if request.text is not None:
            text_verbosity = request.text.verbosity

        return cls(
            max_output_tokens=request.max_output_tokens,
            temperature=request.temperature,
            parallel_tool_calls=request.parallel_tool_calls,
            prompt_cache_key=request.prompt_cache_key,
            safety_identifier=request.safety_identifier,
            thinking=thinking,
            reasoning_summary=reasoning_summary,
            text_verbosity=text_verbosity,
            max_tool_calls=max_tool_calls,
            max_infer_iters=max_infer_iters,
            tool_choice=_tool_choice_from_request(request.tool_choice),
        )

    def to_model_settings(
        self,
    ) -> Optional[ModelSettings | Callable[[RunContext[object]], ModelSettings]]:
        """Convert generation fields into Pydantic AI model settings.

        Request field names are mapped onto the keys Pydantic AI sends to the
        provider. Loop limits are omitted. Unset fields are omitted, and an
        explicit ``False`` is kept.

        A static ``required`` or ``list[str]`` tool choice makes every model
        request call a tool, so the agent can never finish. Those choices are
        returned as a callable: the first model request keeps them, and later
        requests allow a final answer.

        Returns:
            Model settings, a per-request callable when the tool choice forces
            a tool call, or ``None`` when no generation fields are set.

        """
        data: dict[str, object] = {}
        if self.max_output_tokens is not None:
            data["max_tokens"] = self.max_output_tokens
        if self.temperature is not None:
            data["temperature"] = self.temperature
        if self.parallel_tool_calls is not None:
            data["parallel_tool_calls"] = self.parallel_tool_calls
        if self.prompt_cache_key is not None:
            data["openai_prompt_cache_key"] = self.prompt_cache_key
        if self.safety_identifier is not None:
            data["openai_user"] = self.safety_identifier
        if self.thinking is not None:
            data["thinking"] = self.thinking
        if self.reasoning_summary is not None:
            data["openai_reasoning_summary"] = self.reasoning_summary
        if self.text_verbosity is not None:
            data["openai_text_verbosity"] = self.text_verbosity
        if self.tool_choice is not None:
            data["tool_choice"] = self.tool_choice
        if not data:
            return None
        settings = cast(ModelSettings, data)
        tool_choice = settings.get("tool_choice")
        if tool_choice == "required" or isinstance(tool_choice, list):
            return _first_step_tool_choice(settings)
        return settings

    def to_usage_limits(self) -> Optional[UsageLimits]:
        """Convert loop-limit fields into Pydantic AI usage limits.

        Returns:
            Usage limits for the agent run, or ``None`` when no loop limits
            are set. Unset fields keep Pydantic AI usage-limit defaults.

        """
        if self.max_infer_iters is None and self.max_tool_calls is None:
            return None

        limits = UsageLimits(tool_calls_limit=self.max_tool_calls)
        if self.max_infer_iters is not None:
            limits.request_limit = self.max_infer_iters
        return limits


def _tool_choice_from_request(
    tool_choice: ResponseToolChoice | None,
) -> ToolChoice | None:
    """Map a Responses tool choice onto Pydantic AI's tool choice.

    Modes become ``auto``, ``required``, or ``none``. A function tool and a
    named MCP tool become that tool name. File search becomes the knowledge
    tool. An MCP server without a tool name becomes ``required``, because the
    server's tool names are not known yet. An allowed-tools choice with mode
    ``auto`` keeps those tools available alongside a final answer. Mode
    ``required`` limits the model to those tools. An allowed-tools choice
    that names no function, file-search, or named MCP tools omits tool
    choice so the model can answer without a forced call. Forcing values
    are applied on the first model request only.

    Parameters:
        tool_choice: Tool choice from the Responses request, or ``None`` when
            the field was omitted.

    Returns:
        The Pydantic AI tool choice, or ``None`` when the request omitted it
        or an allowed-tools filter named no callable tools.

    """
    if tool_choice is None or isinstance(tool_choice, ToolChoiceMode):
        return _mode_tool_choice(tool_choice)
    if isinstance(tool_choice, ToolChoiceFunction):
        return [tool_choice.name]
    if isinstance(tool_choice, ToolChoiceFileSearch):
        return [_KNOWLEDGE_TOOL_NAME]
    if isinstance(tool_choice, ToolChoiceMCP):
        return [tool_choice.name] if tool_choice.name else "required"
    return _allowed_tools_choice(tool_choice)


def _mode_tool_choice(mode: ToolChoiceMode | None) -> ToolChoiceScalar | None:
    """Map a tool-choice mode onto a Pydantic AI scalar.

    Parameters:
        mode: Requested mode, or ``None`` when tool choice was omitted.

    Returns:
        ``None`` when the mode was omitted, otherwise the matching scalar.

    """
    if mode is None:
        return None
    if mode is ToolChoiceMode.NONE:
        return "none"
    if mode is ToolChoiceMode.REQUIRED:
        return "required"
    return "auto"


def _allowed_tools_choice(
    tool_choice: ToolChoiceAllowedTools,
) -> ToolChoice | None:
    """Map an allowed-tools choice onto named tools.

    Parameters:
        tool_choice: Allowed-tools object from the Responses request.

    Returns:
        The named tools when the choice lists any. Mode ``auto`` also allows
        a final answer, so it can be set on every request. Mode ``required``
        does not, so that value is applied on the first model request only.
        A choice with no resolvable tool names omits tool choice, matching
        the Responses API when no tools remain after filtering.

    """
    names = _allowed_tool_names(tool_choice.tools)
    if not names:
        return None
    if tool_choice.mode == "required":
        return names
    return ToolOrOutput(function_tools=names)


def _first_step_tool_choice(
    settings: ModelSettings,
) -> Callable[[RunContext[object]], ModelSettings]:
    """Force a tool on the first model request, then allow a final answer.

    A static ``required`` or list of names would block every later request
    from producing a final answer. Later requests keep named tools available
    beside a final answer, or use ``auto`` when the choice named no tools.

    Parameters:
        settings: Generation settings, including a forcing tool choice.

    Returns:
        Settings for one model request. The first request keeps the forcing
        choice. Later requests allow a final answer and keep every other
        setting.

    """
    forced = cast(ToolChoice, settings.get("tool_choice"))
    relaxed: ToolChoice = (
        ToolOrOutput(function_tools=list(forced))
        if isinstance(forced, list)
        else "auto"
    )

    def choose(ctx: RunContext[object]) -> ModelSettings:
        """Pick the tool choice for this model request.

        Parameters:
            ctx: Run context. The first model request has ``run_step`` 1.

        Returns:
            Settings for this request.

        """
        # The agent graph increments run_step before the first model request.
        choice = forced if ctx.run_step <= 1 else relaxed
        updated = dict(settings)
        updated["tool_choice"] = choice
        return cast(ModelSettings, updated)

    return choose


def _allowed_tool_names(tools: list[dict[str, Any]]) -> list[str]:
    """Collect function-tool names from an allowed-tools list.

    Parameters:
        tools: Tool entries from an allowed-tools choice. A ``name`` is used
            when present. File search maps to the knowledge tool. An MCP
            server with no tool name is skipped.

    Returns:
        Tool names the model is allowed to call, in request order.

    """
    names: list[str] = []
    for tool in tools:
        name = tool.get("name")
        if isinstance(name, str) and name:
            names.append(name)
        elif tool.get("type") == "file_search":
            names.append(_KNOWLEDGE_TOOL_NAME)
    return names


def _effective_inference_loop_limits(
    request: ResponsesRequest,
) -> tuple[Optional[int], Optional[int]]:
    """Apply configured defaults when loop-limit fields were omitted."""
    max_infer_iters = request.max_infer_iters
    max_tool_calls = request.max_tool_calls
    if "max_infer_iters" not in request.model_fields_set:
        max_infer_iters = configuration.inference.max_infer_iters
    if "max_tool_calls" not in request.model_fields_set:
        max_tool_calls = configuration.inference.max_tool_calls
    return max_infer_iters, max_tool_calls


def resolve_against_profile(
    model_settings: ModelSettings, profile: ModelProfile, model_id: str
) -> ModelSettings:
    """Drop the requested model settings the selected model cannot honor (LCORE-4716).

    The request says what it wants; the model's profile says what it can
    honor. Dropped, with a warning naming the model and the setting: the
    thinking level and the reasoning summary when the model does not reason,
    turning thinking off when the model always reasons, ``parallel_tool_calls``
    when the model has no tools, and every setting the OpenAI-family profile
    lists as unsupported. A knob the profile is silent about is kept, since
    pydantic-ai's model implementation makes the final call. An unsupported
    optional knob is never a request error.

    Parameters:
        model_settings: The settings mapped from the request.
        profile: The selected model's profile, from ``Model.profile``.
        model_id: The ``provider/model`` identifier, for the warnings.

    Returns:
        A new settings mapping holding what the model can honor.

    """
    resolved = cast(ModelSettings, dict(model_settings))

    def drop(names: tuple[str, ...], reason: str) -> None:
        """Remove *names* from the resolved settings, warning for each one present."""
        for name in names:
            if name in resolved:
                logger.warning(
                    "Dropping model setting %s for %s: %s", name, model_id, reason
                )
                del resolved[name]  # type: ignore[misc]

    if profile.get("supports_thinking") is False:
        drop(THINKING_SETTINGS, "the model does not support reasoning")
    elif resolved.get("thinking") is False and profile.get("thinking_always_enabled"):
        drop(("thinking",), "the model always reasons")
    if profile.get("supports_tools") is False:
        drop(("parallel_tool_calls",), "the model does not support tools")
    unsupported = profile.get("openai_unsupported_model_settings")
    if isinstance(unsupported, Sequence):
        drop(
            tuple(str(name) for name in unsupported),
            "the model profile lists it as unsupported",
        )
    return resolved


def resolve_model_settings_for(
    model_settings: Optional[ModelSettingsOrChooser],
    profile: ModelProfile,
    model_id: str,
) -> Optional[ModelSettingsOrChooser]:
    """Resolve converted model settings against the profile, chooser or not.

    ``AgentModelSettings.to_model_settings`` returns a mapping, a per-request
    chooser when the tool choice forces a tool call, or ``None``. The chooser
    is wrapped so each request's settings are resolved the same way.

    Parameters:
        model_settings: The converted settings.
        profile: The selected model's profile.
        model_id: The ``provider/model`` identifier, for the warnings.

    Returns:
        The resolved settings in the same shape they came in.

    """
    if model_settings is None:
        return None
    if callable(model_settings):
        chooser = model_settings

        def resolved_chooser(ctx: RunContext[object]) -> ModelSettings:
            """Resolve the settings the chooser picks for this request."""
            return resolve_against_profile(chooser(ctx), profile, model_id)

        return resolved_chooser
    return resolve_against_profile(model_settings, profile, model_id)
