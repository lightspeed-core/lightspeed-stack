"""Unit tests for output settings built from a Responses request (LCORE-4717)."""

from typing import Any, Optional

import pytest
from pydantic import TypeAdapter
from pydantic_ai import (
    Agent,
    DeferredToolRequests,
    NativeOutput,
    PromptedOutput,
    ToolOutput,
)
from pydantic_ai.models.test import TestModel
from pydantic_ai.profiles import ModelProfile

from agent.types.errors.output import InvalidTextFormatError
from agent.types.settings import AgentSettings
from agent.types.settings.output import OutputSettings
from app.exceptions.mappings.agent_output import AGENT_OUTPUT_HTTP_MAPPINGS
from models.api.requests.responses import ResponsesRequest
from models.api.responses.error import UnprocessableEntityResponse
from tests.unit.app.exceptions.helpers import http_request

NATIVE = ModelProfile(supports_json_schema_output=True, supports_tools=True)
TOOL_ONLY = ModelProfile(supports_json_schema_output=False, supports_tools=True)
PROMPTED_ONLY = ModelProfile(supports_json_schema_output=False, supports_tools=False)
PERSON = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def _params(text: Optional[dict[str, Any]] = None, **fields: Any) -> ResponsesRequest:
    """Build a plain Responses request with the given text configuration."""
    return ResponsesRequest.model_validate(
        {"model": "openai/gpt-x", "input": "hi", "text": text, **fields}
    )


def _output_type(text: Optional[dict[str, Any]], profile: ModelProfile) -> Any:
    """Build the settings from a request and return the output type for *profile*."""
    return OutputSettings.from_responses_request(_params(text)).output_type_for(profile)


def _schema_of(output: Any) -> dict[str, Any]:
    """Return the JSON schema of a StructuredDict, through its output wrapper."""
    wrapped = output.outputs if hasattr(output, "outputs") else output.output
    return TypeAdapter(wrapped).json_schema()


class TestFormatMapping:
    """Each text.format type maps to its output contract."""

    @pytest.mark.parametrize(
        "text", [None, {}, {"format": {"type": "text"}}, {"verbosity": "low"}]
    )
    def test_text_or_absent_is_str(self, text: Optional[dict[str, Any]]) -> None:
        """No format, an empty text object or type text all mean a plain string answer."""
        settings = OutputSettings.from_responses_request(_params(text))
        assert settings == OutputSettings()
        assert settings.output_type_for(NATIVE) is str

    def test_json_object_is_a_free_form_object(self) -> None:
        """The structured type accepts any object."""
        output = _output_type({"format": {"type": "json_object"}}, NATIVE)
        assert isinstance(output, PromptedOutput)
        schema = _schema_of(output)
        assert schema["type"] == "object"
        assert schema.get("additionalProperties") is True
        assert schema["title"] == "json_object"

    def test_json_schema_carries_schema_name_and_description(self) -> None:
        """Schema, name and description are carried into the structured type."""
        settings = OutputSettings.from_responses_request(
            _params(
                {
                    "format": {
                        "type": "json_schema",
                        "name": "person",
                        "description": "A person",
                        "schema": PERSON,
                    }
                }
            )
        )
        assert settings == OutputSettings(
            format_type="json_schema",
            schema=PERSON,
            name="person",
            description="A person",
        )
        schema = _schema_of(settings.output_type_for(NATIVE))
        assert schema["properties"] == PERSON["properties"]
        assert schema["required"] == ["name"]
        assert schema["title"] == "person"
        assert schema["description"] == "A person"

    def test_strict_is_passed_to_the_output_mode(self) -> None:
        """strict reaches the native output wrapper."""
        output = _output_type(
            {
                "format": {
                    "type": "json_schema",
                    "name": "p",
                    "schema": PERSON,
                    "strict": True,
                }
            },
            NATIVE,
        )
        assert isinstance(output, NativeOutput)
        assert output.strict is True


SCHEMA_FORMAT = {"format": {"type": "json_schema", "name": "p", "schema": PERSON}}


class TestOutputModeFollowsTheProfile:
    """The profile decides which structured output mode enforces a json_schema contract."""

    def test_native_when_the_model_supports_json_schema_output(self) -> None:
        """Native structured output is preferred."""
        assert isinstance(_output_type(SCHEMA_FORMAT, NATIVE), NativeOutput)

    def test_tool_when_only_tools_are_supported(self) -> None:
        """Tool-based output comes next."""
        assert isinstance(_output_type(SCHEMA_FORMAT, TOOL_ONLY), ToolOutput)

    def test_prompted_as_the_fallback(self) -> None:
        """Prompted output is the last resort."""
        assert isinstance(_output_type(SCHEMA_FORMAT, PROMPTED_ONLY), PromptedOutput)

    def test_unknown_profile_follows_pydantic_ai_defaults(self) -> None:
        """A silent profile means no native schema output but tools, so tool output."""
        assert isinstance(_output_type(SCHEMA_FORMAT, ModelProfile()), ToolOutput)

    @pytest.mark.parametrize("profile", [NATIVE, TOOL_ONLY, PROMPTED_ONLY])
    def test_json_object_is_always_prompted(self, profile: ModelProfile) -> None:
        """Arbitrary JSON needs no strict schema mode on any model."""
        assert isinstance(
            _output_type({"format": {"type": "json_object"}}, profile), PromptedOutput
        )


@pytest.mark.parametrize(
    ("fmt", "cause"),
    [
        ({"type": "json_schema", "name": "p"}, "schema"),
        ({"type": "json_schema", "schema": PERSON}, "name"),
        ({"type": "json_schema", "name": "p", "schema": {"type": "string"}}, "object"),
        ({"type": "json_schema", "name": "p", "schema": {"properties": []}}, "object"),
    ],
)
def test_incomplete_or_invalid_schema_fails_before_the_run(
    fmt: dict[str, Any], cause: str
) -> None:
    """An invalid or incomplete json_schema fails when the settings are built."""
    with pytest.raises(InvalidTextFormatError) as exc_info:
        OutputSettings.from_responses_request(_params({"format": fmt}))
    assert cause in exc_info.value.cause
    response = AGENT_OUTPUT_HTTP_MAPPINGS[InvalidTextFormatError](
        http_request(),
        exc_info.value,
    )
    assert (
        response.model_dump()
        == UnprocessableEntityResponse(
            response="Invalid text.format",
            cause=exc_info.value.cause,
        ).model_dump()
    )


class TestDeferredToolRequests:
    """Client function tools can end the run, so they join the output type."""

    def test_text_with_function_tools(self) -> None:
        """Plain text plus client functions is a union of str and deferred requests."""
        settings = OutputSettings.from_responses_request(_params(None))
        assert settings.output_type_for(NATIVE, client_function_tools=True) == [
            str,
            DeferredToolRequests,
        ]

    def test_structured_with_function_tools(self) -> None:
        """A structured contract plus client functions keeps the wrapped type first."""
        output = OutputSettings.from_responses_request(
            _params({"format": {"type": "json_object"}})
        ).output_type_for(NATIVE, client_function_tools=True)
        assert isinstance(output, list)
        assert isinstance(output[0], PromptedOutput)
        assert output[1] is DeferredToolRequests

    def test_without_client_function_tools_nothing_is_deferred(self) -> None:
        """Server-side tools run inside the loop; the flag stays off for them."""
        settings = OutputSettings.from_responses_request(_params(None))
        assert settings.output_type_for(NATIVE) is str

    def test_agent_accepts_the_union(self) -> None:
        """pydantic-ai takes the produced union as an agent output type."""
        output = OutputSettings.from_responses_request(
            _params({"format": {"type": "json_schema", "name": "p", "schema": PERSON}})
        ).output_type_for(TOOL_ONLY, client_function_tools=True)
        Agent(TestModel(), output_type=output)


def test_agent_settings_default_to_plain_text() -> None:
    """A query answers in plain text with no deferred client tools."""
    settings = AgentSettings(provider="openai", model="gpt-x")
    assert settings.output == OutputSettings()
    assert settings.output.output_type_for(NATIVE) is str


def test_hand_built_json_schema_settings_without_a_schema_are_rejected() -> None:
    """Settings assembled by hand get the same rejection the request path gives."""
    with pytest.raises(InvalidTextFormatError):
        OutputSettings(format_type="json_schema", name="p").output_type_for(NATIVE)
