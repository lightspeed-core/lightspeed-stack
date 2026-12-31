"""Unit tests for AG-UI request models."""

from typing import Any

import pytest
from pydantic import ValidationError

from knowledge.sources.okp import OkpProductFilter
from models.api.requests import AGUIForwardedProps, AGUIRunAgentInput

THREAD_ID = "123e4567-e89b-12d3-a456-426614174000"
RUN_ID = "run-1"


def _run_input_payload(**overrides: Any) -> dict[str, Any]:
    """Build a minimal valid camel-case AG-UI RunAgentInput payload.

    Parameters:
        overrides: Keys to add to or replace in the base payload.

    Returns:
        A dictionary suitable for ``AGUIRunAgentInput.model_validate``.

    """
    payload: dict[str, Any] = {
        "threadId": THREAD_ID,
        "runId": RUN_ID,
        "state": None,
        "messages": [{"id": "msg-1", "role": "user", "content": "Hello"}],
        "tools": [],
        "context": [],
    }
    payload.update(overrides)
    return payload


class TestAGUIForwardedProps:
    """Test cases for the AGUIForwardedProps model."""

    def test_defaults(self) -> None:
        """Empty input produces the documented default values."""
        props = AGUIForwardedProps.model_validate({})

        assert props.provider is None
        assert props.model is None
        assert props.mode == "client"
        assert props.system_prompt is None
        assert props.no_tools is False
        assert props.vector_store_ids is None
        assert props.shield_ids is None
        assert props.okp_products is None

    def test_camel_case_aliases(self) -> None:
        """Camel-case keys populate the corresponding snake-case fields."""
        props = AGUIForwardedProps.model_validate(
            {
                "provider": "openai",
                "model": "gpt-4o-mini",
                "mode": "server",
                "systemPrompt": "You are a helpful assistant",
                "noTools": True,
                "vectorStoreIds": ["ocp_docs", "knowledge_base"],
                "shieldIds": ["topic-guard"],
            }
        )

        assert props.provider == "openai"
        assert props.model == "gpt-4o-mini"
        assert props.mode == "server"
        assert props.system_prompt == "You are a helpful assistant"
        assert props.no_tools is True
        assert props.vector_store_ids == ["ocp_docs", "knowledge_base"]
        assert props.shield_ids == ["topic-guard"]

    def test_snake_case_field_names(self) -> None:
        """Snake-case field names are also accepted."""
        props = AGUIForwardedProps.model_validate(
            {
                "system_prompt": "Prompt",
                "no_tools": True,
                "vector_store_ids": ["vs1"],
                "shield_ids": ["s1"],
            }
        )

        assert props.system_prompt == "Prompt"
        assert props.no_tools is True
        assert props.vector_store_ids == ["vs1"]
        assert props.shield_ids == ["s1"]

    def test_dump_by_alias(self) -> None:
        """Dumping by alias produces camel-case keys."""
        props = AGUIForwardedProps.model_validate(
            {"systemPrompt": "Prompt", "noTools": True}
        )
        dumped = props.model_dump(by_alias=True)

        assert dumped["systemPrompt"] == "Prompt"
        assert dumped["noTools"] is True
        assert "system_prompt" not in dumped

    @pytest.mark.parametrize("mode", ["client", "server"])
    def test_valid_modes(self, mode: str) -> None:
        """Both supported modes are accepted."""
        props = AGUIForwardedProps.model_validate({"mode": mode})
        assert props.mode == mode

    def test_invalid_mode(self) -> None:
        """An unsupported mode is rejected."""
        with pytest.raises(ValidationError):
            AGUIForwardedProps.model_validate({"mode": "hybrid"})

    def test_model_without_provider(self) -> None:
        """Specifying a model without a provider is rejected."""
        with pytest.raises(
            ValidationError, match="Provider must be specified if model is specified"
        ):
            AGUIForwardedProps.model_validate({"model": "gpt-4o-mini"})

    def test_provider_without_model(self) -> None:
        """Specifying a provider without a model is rejected."""
        with pytest.raises(
            ValidationError, match="Model must be specified if provider is specified"
        ):
            AGUIForwardedProps.model_validate({"provider": "openai"})

    def test_extra_fields_allowed(self) -> None:
        """Unknown keys are retained because extra fields are allowed."""
        props = AGUIForwardedProps.model_validate({"customKey": "value"})

        assert props.model_extra == {"customKey": "value"}

    def test_okp_products_parse_into_filters(self) -> None:
        """JSON product entries become a list of OKP product filters."""
        props = AGUIForwardedProps.model_validate(
            {
                "okpProducts": [
                    {
                        "product": "openshift_container_platform",
                        "versions": ["4.19", "4.20"],
                    },
                    {"product": "rhel"},
                ]
            }
        )

        assert props.okp_products == [
            OkpProductFilter("openshift_container_platform", ("4.19", "4.20")),
            OkpProductFilter("rhel"),
        ]

    def test_okp_products_missing_product_rejected(self) -> None:
        """A product entry without the product name is rejected."""
        with pytest.raises(ValidationError):
            AGUIForwardedProps.model_validate({"okpProducts": [{"versions": ["1"]}]})

    def test_json_schema_example_is_valid(self) -> None:
        """The JSON schema example validates against the model."""
        example = AGUIForwardedProps.model_json_schema()["examples"][0]
        props = AGUIForwardedProps.model_validate(example)

        assert props.provider == "openai"
        assert props.model == "gpt-4o-mini"
        assert props.system_prompt == "You are a helpful assistant"
        assert props.okp_products == [
            OkpProductFilter("openshift_container_platform", ("4.19", "4.20"))
        ]


class TestAGUIRunAgentInput:
    """Test cases for the AGUIRunAgentInput model."""

    def test_minimal_payload(self) -> None:
        """A minimal payload validates and gets default forwarded props."""
        run_input = AGUIRunAgentInput.model_validate(_run_input_payload())

        assert run_input.thread_id == THREAD_ID
        assert run_input.run_id == RUN_ID
        assert len(run_input.messages) == 1
        assert run_input.messages[0].content == "Hello"
        assert run_input.tools == []
        assert run_input.context == []
        assert isinstance(run_input.forwarded_props, AGUIForwardedProps)
        assert run_input.forwarded_props.mode == "client"
        assert run_input.forwarded_props.provider is None

    def test_default_forwarded_props_not_shared(self) -> None:
        """Each instance gets its own default forwarded props object."""
        first = AGUIRunAgentInput.model_validate(_run_input_payload())
        second = AGUIRunAgentInput.model_validate(_run_input_payload())

        assert first.forwarded_props is not second.forwarded_props

    def test_forwarded_props_parsed(self) -> None:
        """Forwarded props are parsed into the typed AGUIForwardedProps model."""
        run_input = AGUIRunAgentInput.model_validate(
            _run_input_payload(
                forwardedProps={
                    "provider": "openai",
                    "model": "gpt-4o-mini",
                    "mode": "server",
                    "noTools": True,
                }
            )
        )

        props = run_input.forwarded_props
        assert isinstance(props, AGUIForwardedProps)
        assert props.provider == "openai"
        assert props.model == "gpt-4o-mini"
        assert props.mode == "server"
        assert props.no_tools is True

    def test_snake_case_field_names(self) -> None:
        """Snake-case top-level field names are also accepted."""
        payload = _run_input_payload(forwarded_props={"mode": "server"})
        payload["thread_id"] = payload.pop("threadId")
        payload["run_id"] = payload.pop("runId")

        run_input = AGUIRunAgentInput.model_validate(payload)

        assert run_input.thread_id == THREAD_ID
        assert run_input.run_id == RUN_ID
        assert run_input.forwarded_props.mode == "server"

    def test_invalid_forwarded_props_rejected(self) -> None:
        """Validation errors in forwarded props propagate to the outer model."""
        with pytest.raises(
            ValidationError, match="Model must be specified if provider is specified"
        ):
            AGUIRunAgentInput.model_validate(
                _run_input_payload(forwardedProps={"provider": "openai"})
            )

    @pytest.mark.parametrize("missing", ["threadId", "runId", "messages"])
    def test_missing_required_field(self, missing: str) -> None:
        """Required RunAgentInput fields must be present."""
        payload = _run_input_payload()
        del payload[missing]

        with pytest.raises(ValidationError):
            AGUIRunAgentInput.model_validate(payload)

    def test_extra_fields_allowed(self) -> None:
        """Unknown top-level keys are retained because extra fields are allowed."""
        run_input = AGUIRunAgentInput.model_validate(
            _run_input_payload(customKey="value")
        )

        assert run_input.model_extra is not None
        assert run_input.model_extra.get("customKey") == "value"

    def test_dump_by_alias(self) -> None:
        """Dumping by alias produces camel-case keys including forwarded props."""
        run_input = AGUIRunAgentInput.model_validate(
            _run_input_payload(forwardedProps={"systemPrompt": "Prompt"})
        )
        dumped = run_input.model_dump(by_alias=True)

        assert dumped["threadId"] == THREAD_ID
        assert dumped["runId"] == RUN_ID
        assert dumped["forwardedProps"]["systemPrompt"] == "Prompt"

    def test_json_schema_example_is_valid(self) -> None:
        """The JSON schema example validates against the model."""
        example = AGUIRunAgentInput.model_json_schema()["examples"][0]
        run_input = AGUIRunAgentInput.model_validate(example)

        assert run_input.thread_id == "123e4567-e89b-12d3-a456-426614174000"
        assert run_input.run_id == "run-1"
        assert run_input.forwarded_props.provider == "openai"
        assert run_input.forwarded_props.model == "gpt-4o-mini"
