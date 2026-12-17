"""Unit tests for model settings built from a query or Responses request."""

import logging
from types import SimpleNamespace
from typing import cast

import pytest
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.settings import ModelSettings, ToolOrOutput
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import UsageLimits

from agent.types.settings.model import (
    AgentModelSettings,
    resolve_against_profile,
    resolve_model_settings_for,
)
from configuration import configuration
from models.api.requests import QueryRequest
from models.api.requests.responses import ResponsesRequest
from responses.models import (
    ResponseReasoning,
    ResponseText,
    ToolChoiceAllowedTools,
    ToolChoiceFileSearch,
    ToolChoiceFunction,
    ToolChoiceMCP,
    ToolChoiceMode,
)


def test_from_query_request_returns_empty_settings() -> None:
    """A query does not set generation or loop limits."""
    request = QueryRequest(query="What is Kubernetes?")

    assert AgentModelSettings.from_query_request(request) == AgentModelSettings()


def test_from_responses_request_minimal_request() -> None:
    """A bare Responses request yields empty optional fields."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(input="hello")
    )

    assert settings == AgentModelSettings(
        max_tool_calls=configuration.inference.max_tool_calls,
        max_infer_iters=configuration.inference.max_infer_iters,
    )
    assert settings.to_model_settings() is None
    assert settings.to_usage_limits() is not None


def test_from_responses_request_maps_generation_fields() -> None:
    """Generation knobs are stored and dumped under Pydantic AI keys."""
    request = ResponsesRequest(
        input="hello",
        max_output_tokens=64,
        temperature=0.5,
        parallel_tool_calls=True,
        prompt_cache_key="ck",
        safety_identifier="sid",
        reasoning=ResponseReasoning(effort="high", summary="detailed"),
        text=ResponseText(verbosity="low"),
        max_tool_calls=9,
        max_infer_iters=8,
        store=False,
        stream=True,
        instructions="system",
    )

    settings = AgentModelSettings.from_responses_request(request)

    assert settings == AgentModelSettings(
        max_output_tokens=64,
        temperature=0.5,
        parallel_tool_calls=True,
        prompt_cache_key="ck",
        safety_identifier="sid",
        thinking="high",
        reasoning_summary="detailed",
        text_verbosity="low",
        max_tool_calls=9,
        max_infer_iters=8,
    )
    assert settings.to_model_settings() == {
        "max_tokens": 64,
        "temperature": 0.5,
        "parallel_tool_calls": True,
        "openai_prompt_cache_key": "ck",
        "openai_user": "sid",
        "thinking": "high",
        "openai_reasoning_summary": "detailed",
        "openai_text_verbosity": "low",
    }


def test_from_responses_request_maps_reasoning_none_to_thinking_false() -> None:
    """Effort none becomes Pydantic AI thinking=False."""
    request = ResponsesRequest(
        input="hello",
        reasoning=ResponseReasoning(effort="none"),
    )

    settings = AgentModelSettings.from_responses_request(request)

    assert settings.thinking is False
    assert settings.to_model_settings() == {"thinking": False}


def test_to_model_settings_keeps_explicit_false() -> None:
    """An explicit false parallel-tool-calls flag is preserved."""
    settings = AgentModelSettings(temperature=0.2, parallel_tool_calls=False)

    assert settings.to_model_settings() == {
        "temperature": 0.2,
        "parallel_tool_calls": False,
    }


def test_to_model_settings_omits_loop_limits() -> None:
    """Loop limits are usage caps, not model settings."""
    settings = AgentModelSettings(max_tool_calls=2, max_infer_iters=4)

    assert settings.to_model_settings() is None


def test_to_model_settings_applies_each_provider_key() -> None:
    """Each renamed field is emitted under its Pydantic AI key alone."""
    assert AgentModelSettings(max_output_tokens=10).to_model_settings() == {
        "max_tokens": 10
    }
    assert AgentModelSettings(prompt_cache_key="ck").to_model_settings() == {
        "openai_prompt_cache_key": "ck"
    }
    assert AgentModelSettings(safety_identifier="sid").to_model_settings() == {
        "openai_user": "sid"
    }
    assert AgentModelSettings(reasoning_summary="auto").to_model_settings() == {
        "openai_reasoning_summary": "auto"
    }
    assert AgentModelSettings(text_verbosity="high").to_model_settings() == {
        "openai_text_verbosity": "high"
    }


def test_from_responses_request_uses_reasoning_summary() -> None:
    """Reasoning summary is taken from the summary field."""
    request = ResponsesRequest(
        input="hello",
        reasoning=ResponseReasoning(summary="auto"),
    )

    settings = AgentModelSettings.from_responses_request(request)

    assert settings.reasoning_summary == "auto"
    assert settings.to_model_settings() == {"openai_reasoning_summary": "auto"}


def test_to_usage_limits_maps_loop_caps() -> None:
    """Loop limits map onto usage-limit request and tool-call caps."""
    settings = AgentModelSettings(max_infer_iters=7, max_tool_calls=4)

    assert settings.to_usage_limits() == UsageLimits(
        request_limit=7, tool_calls_limit=4
    )


def test_to_usage_limits_preserves_default_request_limit() -> None:
    """Only max_tool_calls keeps the default request limit."""
    limits = AgentModelSettings(max_tool_calls=2).to_usage_limits()

    assert limits is not None
    assert limits.tool_calls_limit == 2
    assert limits.request_limit == 50


def test_to_usage_limits_maps_infer_iters_only() -> None:
    """Only max_infer_iters sets request_limit and leaves tool_calls_limit unset."""
    limits = AgentModelSettings(max_infer_iters=3).to_usage_limits()

    assert limits == UsageLimits(request_limit=3, tool_calls_limit=None)


def _tool_choice_at(settings: AgentModelSettings, run_step: int) -> object:
    """Read the tool choice Pydantic AI would send on one model request."""
    model_settings = settings.to_model_settings()
    assert model_settings is not None
    if not callable(model_settings):
        return model_settings["tool_choice"]
    ctx = cast(RunContext[object], SimpleNamespace(run_step=run_step))
    return model_settings(ctx)["tool_choice"]


def test_from_responses_request_maps_tool_choice_modes() -> None:
    """Tool choice modes become Pydantic AI scalars."""
    for mode, expected in (
        (ToolChoiceMode.AUTO, "auto"),
        (ToolChoiceMode.REQUIRED, "required"),
        (ToolChoiceMode.NONE, "none"),
    ):
        settings = AgentModelSettings.from_responses_request(
            ResponsesRequest(input="hello", tool_choice=mode)
        )

        assert settings.tool_choice == expected
        assert _tool_choice_at(settings, 1) == expected
        if expected == "required":
            assert callable(settings.to_model_settings())
            assert _tool_choice_at(settings, 2) == "auto"


def test_from_responses_request_maps_a_function_tool_choice() -> None:
    """A function tool choice becomes that function name."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceFunction(name="lookup"),
        )
    )

    assert settings.tool_choice == ["lookup"]
    assert _tool_choice_at(settings, 1) == ["lookup"]
    assert _tool_choice_at(settings, 2) == ToolOrOutput(function_tools=["lookup"])


def test_from_responses_request_maps_file_search_to_the_knowledge_tool() -> None:
    """File search becomes the knowledge function tool."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(input="hello", tool_choice=ToolChoiceFileSearch())
    )

    assert settings.tool_choice == ["search_knowledge"]


def test_from_responses_request_maps_a_named_mcp_tool_choice() -> None:
    """A named MCP tool choice becomes that tool name."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceMCP(server_label="docs", name="read"),
        )
    )

    assert settings.tool_choice == ["read"]


def test_from_responses_request_maps_an_unnamed_mcp_server_to_required() -> None:
    """An MCP server without a tool name forces some tool call."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceMCP(server_label="docs"),
        )
    )

    assert settings.tool_choice == "required"
    assert _tool_choice_at(settings, 1) == "required"
    assert _tool_choice_at(settings, 2) == "auto"


def test_from_responses_request_maps_required_allowed_tools() -> None:
    """Required allowed tools limit the model to the named tools."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceAllowedTools(
                mode="required",
                tools=[
                    {"type": "function", "name": "lookup"},
                    {"type": "mcp", "server_label": "docs", "name": "read"},
                    {"type": "file_search"},
                    {"type": "mcp", "server_label": "search"},
                ],
            ),
        )
    )

    assert settings.tool_choice == ["lookup", "read", "search_knowledge"]
    assert _tool_choice_at(settings, 1) == ["lookup", "read", "search_knowledge"]
    assert _tool_choice_at(settings, 2) == ToolOrOutput(
        function_tools=["lookup", "read", "search_knowledge"]
    )


def test_from_responses_request_maps_auto_allowed_tools() -> None:
    """Auto allowed tools keep those tools available alongside a final answer."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceAllowedTools(
                tools=[{"type": "function", "name": "lookup"}]
            ),
        )
    )

    assert settings.tool_choice == ToolOrOutput(function_tools=["lookup"])


def test_from_responses_request_omits_allowed_tools_without_names() -> None:
    """An allowed-tools choice with no resolvable names omits tool choice."""
    auto_settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceAllowedTools(
                mode="auto",
                tools=[{"type": "mcp", "server_label": "docs"}],
            ),
        )
    )
    required_settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            tool_choice=ToolChoiceAllowedTools(
                mode="required",
                tools=[{"non-existing": "tool"}],
            ),
        )
    )

    assert auto_settings.tool_choice is None
    assert required_settings.tool_choice is None


def test_forcing_tool_choice_keeps_other_settings_on_later_requests() -> None:
    """A forcing tool choice still sends the other generation settings."""
    settings = AgentModelSettings.from_responses_request(
        ResponsesRequest(
            input="hello",
            temperature=0.2,
            tool_choice=ToolChoiceMode.REQUIRED,
        )
    )
    model_settings = settings.to_model_settings()

    assert callable(model_settings)
    first = cast(RunContext[object], SimpleNamespace(run_step=1))
    later = cast(RunContext[object], SimpleNamespace(run_step=2))
    assert model_settings(first) == {"temperature": 0.2, "tool_choice": "required"}
    assert model_settings(later) == {"temperature": 0.2, "tool_choice": "auto"}


def test_to_usage_limits_returns_none_when_empty() -> None:
    """No loop limits yields None."""
    assert AgentModelSettings(temperature=0.1).to_usage_limits() is None


def _requested(**fields: object) -> ModelSettings:
    """Build converted model settings for a request with the given fields."""
    settings = AgentModelSettings(**fields).to_model_settings()  # type: ignore[arg-type]
    assert isinstance(settings, dict)
    return cast(ModelSettings, settings)


class TestResolveAgainstProfile:
    """The selected model's profile decides which requested settings survive (LCORE-4716)."""

    def test_unknown_profile_keeps_everything(self) -> None:
        """A profile that says nothing about a knob leaves it alone."""
        requested = _requested(
            temperature=0.3, parallel_tool_calls=True, thinking="low"
        )
        assert (
            resolve_against_profile(requested, ModelProfile(), "openai/gpt-x")
            == requested
        )

    def test_thinking_is_dropped_when_the_model_cannot_think(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Reasoning effort and summary go together when thinking is unsupported."""
        requested = _requested(
            temperature=0.3, thinking="high", reasoning_summary="auto"
        )
        with caplog.at_level(logging.WARNING):
            resolved = resolve_against_profile(
                requested, ModelProfile(supports_thinking=False), "openai/gpt-x"
            )
        assert resolved == {"temperature": 0.3}
        assert "thinking" in caplog.text
        assert "openai/gpt-x" in caplog.text

    def test_turning_thinking_off_on_an_always_on_model_is_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """effort 'none' cannot be honored by a model that always reasons."""
        requested = _requested(thinking=False)
        with caplog.at_level(logging.WARNING):
            resolved = resolve_against_profile(
                requested,
                ModelProfile(supports_thinking=True, thinking_always_enabled=True),
                "openai/o-x",
            )
        assert not resolved
        assert "always" in caplog.text

    def test_parallel_tool_calls_dropped_without_tools(self) -> None:
        """A model without tool support has no parallel tool calls to configure."""
        requested = _requested(parallel_tool_calls=False, temperature=0.1)
        resolved = resolve_against_profile(
            requested, ModelProfile(supports_tools=False), "openai/gpt-x"
        )
        assert resolved == {"temperature": 0.1}

    def test_profile_unsupported_settings_are_dropped(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Knobs the OpenAI-family profile lists as unsupported go, one warning each."""
        requested = _requested(
            temperature=0.3, max_output_tokens=100, parallel_tool_calls=True
        )
        profile = OpenAIModelProfile(
            openai_unsupported_model_settings=("temperature", "parallel_tool_calls")
        )
        with caplog.at_level(logging.WARNING):
            resolved = resolve_against_profile(requested, profile, "cerebras/llama")
        assert resolved == {"max_tokens": 100}
        assert caplog.text.count("cerebras/llama") == 2

    def test_requested_settings_are_not_mutated(self) -> None:
        """Resolution returns a new mapping."""
        requested = _requested(thinking="low")
        resolve_against_profile(requested, ModelProfile(supports_thinking=False), "m")
        assert requested == {"thinking": "low"}


class TestResolveModelSettingsFor:
    """The factory-facing helper handles every shape to_model_settings returns."""

    def test_none_stays_none(self) -> None:
        """No requested settings, nothing to resolve."""
        assert resolve_model_settings_for(None, ModelProfile(), "m") is None

    def test_mapping_is_resolved(self) -> None:
        """A plain mapping is resolved in place of itself."""
        resolved = resolve_model_settings_for(
            _requested(thinking="low", temperature=0.2),
            ModelProfile(supports_thinking=False),
            "m",
        )
        assert resolved == {"temperature": 0.2}

    def test_chooser_is_resolved_per_request(self) -> None:
        """A forced tool choice returns a chooser; its result is resolved too."""
        chooser = AgentModelSettings(
            tool_choice="required", thinking="low", temperature=0.2
        ).to_model_settings()
        assert callable(chooser)
        resolved = resolve_model_settings_for(
            chooser, ModelProfile(supports_thinking=False), "m"
        )
        assert callable(resolved)
        first = resolved(cast(RunContext[object], SimpleNamespace(run_step=1)))
        assert first == {"temperature": 0.2, "tool_choice": "required"}
        later = resolved(cast(RunContext[object], SimpleNamespace(run_step=2)))
        assert "thinking" not in later
