"""Unit tests for utils/otel_tracing.py functions."""

import json
import re
from collections.abc import Generator
from typing import Any

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.sdk.trace.sampling import TraceIdRatioBased

from models.common.moderation import ShieldModerationBlocked, ShieldModerationPassed
from models.common.turn_summary import (
    RAGChunk,
    ToolCallSummary,
    ToolResultSummary,
    TurnSummary,
)
from utils.otel_tracing import (
    SpanAttributes,
    SpanEvents,
    add_span_event,
    anonymize_value,
    llm_inference_span_attributes,
    record_exception,
    root_span_turn_attributes,
    set_span_attributes,
    shield_span_attributes,
)
from utils.token_counter import TokenCounter


@pytest.fixture(name="otel")
def otel_fixture() -> Generator[Any, None, None]:
    """Provides an isolated tracer and exporter instance."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("unit-test-tracer")

    yield tracer, exporter

    exporter.clear()
    provider.shutdown()


OtelFixture = Any


class TestAnonymizeValue:
    """Tests for anonymize_value function."""

    def test_short_string_no_content_leak(self) -> None:
        """Test that short strings are fully anonymized with no content leak."""
        input_value = "MySensitiveData"
        result = anonymize_value(input_value, max_length=50)
        # Verify the actual input content doesn't appear (not just hash metadata)
        assert "MySensitiveData" not in result
        assert "Sensitive" not in result
        assert "[hash:" in result
        assert ":short:" in result
        assert f"len={len(input_value)}]" in result

    def test_long_string_no_content_leak(self) -> None:
        """Test that long strings are fully anonymized with no content leak."""
        input_value = "ThisIsVeryLongSensitiveUserInputThatExceedsMaxLength" * 2
        result = anonymize_value(input_value, max_length=50)
        # Verify the actual input content doesn't appear
        assert "ThisIsVeryLongSensitiveUserInputThatExceedsMaxLength" not in result
        assert "Sensitive" not in result
        assert "UserInput" not in result
        assert "[hash:" in result
        assert ":long:" in result
        assert f"len={len(input_value)}]" in result

    def test_exact_max_length_classified_as_long(self) -> None:
        """Test the max_length boundary: 50 chars = short, 51 chars = long."""
        # Test at exactly max_length (50 chars) - should be short
        input_at_boundary = "BoundaryTest" * 4 + "12"  # Exactly 50 chars
        result_at_boundary = anonymize_value(input_at_boundary, max_length=50)
        assert "BoundaryTest" not in result_at_boundary  # No content leak
        assert ":short:" in result_at_boundary
        assert "len=50]" in result_at_boundary

        # Test at max_length + 1 (51 chars) - should be long
        input_over_boundary = "OverBoundaryTest" * 3 + "123"  # Exactly 51 chars
        result_over_boundary = anonymize_value(input_over_boundary, max_length=50)
        assert "OverBoundaryTest" not in result_over_boundary  # No content leak
        assert ":long:" in result_over_boundary
        assert "len=51]" in result_over_boundary

    def test_custom_max_length(self) -> None:
        """Test with custom max_length parameter."""
        input_value = "PersonalIdentifiableInformation"
        result = anonymize_value(input_value, max_length=4)
        assert "PersonalIdentifiableInformation" not in result
        assert "Personal" not in result
        assert ":long:" in result
        assert f"len={len(input_value)}]" in result

    def test_empty_string(self) -> None:
        """Test with empty string."""
        result = anonymize_value("", max_length=50)
        assert "[hash:" in result
        assert ":short:" in result
        assert "len=0]" in result

    def test_hash_consistency(self) -> None:
        """Test that same input produces same hash digest."""
        input_str = "RepeatedSensitiveValue" * 20
        result1 = anonymize_value(input_str, max_length=10)
        result2 = anonymize_value(input_str, max_length=10)
        assert result1 == result2
        # Verify no content leak
        assert "RepeatedSensitiveValue" not in result1
        assert "Sensitive" not in result1

    def test_hash_uniqueness(self) -> None:
        """Test that different inputs produce different hashes."""
        result1 = anonymize_value("ConfidentialUserQuery1")
        result2 = anonymize_value("ConfidentialUserQuery2")
        assert result1 != result2
        # Verify no content leak
        assert "ConfidentialUserQuery" not in result1
        assert "ConfidentialUserQuery" not in result2
        assert "Confidential" not in result1
        assert "Confidential" not in result2

    def test_hmac_deterministic_with_env_secret(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Test that HMAC produces deterministic results with environment secret."""
        # Set a known secret
        monkeypatch.setenv("OTEL_ANONYMIZATION_SECRET", "test-secret-key")
        input_value = "SensitiveData"
        result1 = anonymize_value(input_value)
        result2 = anonymize_value(input_value)
        # Same input with same secret should produce identical output
        assert result1 == result2
        # Verify no content leak
        assert "SensitiveData" not in result1
        # Verify it's using 16 hex chars (64 bits)
        match = re.search(r"\[hash:([0-9a-f]+):", result1)
        assert match is not None
        assert len(match.group(1)) == 16  # 16 hex chars = 64 bits

    def test_missing_secret_raises_when_span_recording(
        self, monkeypatch: pytest.MonkeyPatch, otel: OtelFixture
    ) -> None:
        """Missing secret raises while the current span is being recorded."""
        tracer, _ = otel
        # Remove the secret that was set by the autouse fixture
        monkeypatch.delenv("OTEL_ANONYMIZATION_SECRET", raising=False)
        with (
            tracer.start_as_current_span("request"),
            pytest.raises(
                ValueError,
                match=r"OTEL anonymization secret not configured.*"
                r"OTEL_ANONYMIZATION_SECRET",
            ),
        ):
            anonymize_value("test-value")

    def test_missing_secret_without_active_span_returns_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no active (recording) span, a missing secret yields a placeholder."""
        monkeypatch.delenv("OTEL_ANONYMIZATION_SECRET", raising=False)
        result = anonymize_value("test-value")
        assert result == "[otel-disabled:len=10]"
        assert "test-value" not in result

    def test_missing_secret_with_disabled_sdk_returns_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A disabled SDK yields a non-recording span, so no secret is required."""
        monkeypatch.delenv("OTEL_ANONYMIZATION_SECRET", raising=False)
        # TracerProvider reads OTEL_SDK_DISABLED at construction; a disabled SDK
        # produces non-recording spans.
        monkeypatch.setenv("OTEL_SDK_DISABLED", "true")
        provider = TracerProvider()
        try:
            tracer = provider.get_tracer("disabled-tracer")
            with tracer.start_as_current_span("request"):
                result = anonymize_value("test-value")
        finally:
            provider.shutdown()
        assert result == "[otel-disabled:len=10]"
        assert "test-value" not in result

    def test_missing_secret_with_sampled_out_span_returns_placeholder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An enabled SDK that samples the span out is still non-recording.

        This is the distinct case where tracing is on but this trace is dropped by
        the sampler, so the span is never exported and no secret is required.
        """
        monkeypatch.delenv("OTEL_ANONYMIZATION_SECRET", raising=False)
        monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
        provider = TracerProvider(sampler=TraceIdRatioBased(0.0))
        try:
            tracer = provider.get_tracer("sampled-out-tracer")
            with tracer.start_as_current_span("request"):
                result = anonymize_value("test-value")
        finally:
            provider.shutdown()
        assert result == "[otel-disabled:len=10]"
        assert "test-value" not in result


class TestSetSpanAttributes:
    """Tests for set_span_attributes function."""

    def test_set_single_attribute(self, otel: Generator[Any, Any, Any]) -> None:
        """Test setting a single attribute on a span."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            set_span_attributes(span, {SpanAttributes.SESSION_ID: "test-session-123"})

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        assert spans[0].attributes[SpanAttributes.SESSION_ID] == "test-session-123"

    def test_set_multiple_attributes(self, otel: Generator[Any, Any, Any]) -> None:
        """Test setting multiple attributes on a span."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            set_span_attributes(
                span,
                {
                    SpanAttributes.USER_ID: "user-456",
                    SpanAttributes.LLM_MODEL_ID: "gpt-5.6-luna",
                    SpanAttributes.LLM_USAGE_INPUT_TOKENS: 100,
                    SpanAttributes.LLM_USAGE_OUTPUT_TOKENS: 50,
                },
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        attrs = spans[0].attributes
        assert attrs[SpanAttributes.USER_ID] == "user-456"
        assert attrs[SpanAttributes.LLM_MODEL_ID] == "gpt-5.6-luna"
        assert attrs[SpanAttributes.LLM_USAGE_INPUT_TOKENS] == 100
        assert attrs[SpanAttributes.LLM_USAGE_OUTPUT_TOKENS] == 50

    def test_set_attributes_with_list(self, otel: Generator[Any, Any, Any]) -> None:
        """Test setting attributes with list values."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            set_span_attributes(
                span,
                {
                    SpanAttributes.RAG_SOURCES: [
                        "http://example.com/doc1",
                        "http://example.com/doc2",
                    ],
                    SpanAttributes.TOOL_CALLS_NAMES: ["search", "calculator"],
                },
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        attrs = spans[0].attributes
        # OTel standardizes sequences as tuples internally
        assert attrs[SpanAttributes.RAG_SOURCES] == (
            "http://example.com/doc1",
            "http://example.com/doc2",
        )
        assert attrs[SpanAttributes.TOOL_CALLS_NAMES] == ("search", "calculator")

    def test_set_empty_attributes(self, otel: Generator[Any, Any, Any]) -> None:
        """Test setting empty attributes dict."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            set_span_attributes(span, {})

        spans = exporter.get_finished_spans()
        assert len(spans) == 1


class TestEvalSpanAttributes:
    """Tests for eval-oriented span attribute helpers."""

    def test_shield_span_attributes(self) -> None:
        """Helper emits shield decision and reason when blocked."""
        passed = shield_span_attributes(ShieldModerationPassed())
        assert passed[SpanAttributes.SHIELD_RESULT] == "passed"
        assert SpanAttributes.SHIELD_REASON not in passed

        blocked = shield_span_attributes(
            ShieldModerationBlocked(message="blocked by policy", moderation_id="m1")
        )
        assert blocked[SpanAttributes.SHIELD_RESULT] == "blocked"
        assert blocked[SpanAttributes.SHIELD_REASON] == "blocked by policy"

    def test_llm_inference_and_root_span_attributes(self) -> None:
        """Helpers split turn-summary fields across llm.inference and root spans."""
        summary = TurnSummary(
            llm_response="hello",
            rag_chunks=[
                RAGChunk(
                    content="chunk",
                    source="docs",
                    score=0.9,
                    attributes={"title": "t"},
                )
            ],
            tool_calls=[
                ToolCallSummary(id="c1", name="search", args={"q": "x"}),
            ],
            tool_results=[
                ToolResultSummary(id="c1", status="success", content="ok", round=1),
            ],
            token_usage=TokenCounter(input_tokens=3, output_tokens=2),
        )
        llm_attrs = llm_inference_span_attributes(summary, "gpt", "openai", 1.25)
        assert llm_attrs[SpanAttributes.LLM_MODEL_ID] == "gpt"
        assert llm_attrs[SpanAttributes.LLM_PROVIDER_ID] == "openai"
        assert llm_attrs[SpanAttributes.INFERENCE_TIME] == 1.25
        assert llm_attrs[SpanAttributes.LLM_USAGE_INPUT_TOKENS] == 3
        assert llm_attrs[SpanAttributes.LLM_USAGE_OUTPUT_TOKENS] == 2
        assert json.loads(llm_attrs[SpanAttributes.RAG_CHUNKS])[0]["content"] == "chunk"
        assert json.loads(llm_attrs[SpanAttributes.TOOL_CALLS])[0]["args"] == {"q": "x"}
        assert json.loads(llm_attrs[SpanAttributes.TOOL_RESULTS])[0]["round"] == 1

        root_attrs = root_span_turn_attributes(summary, "conv-1", True)
        assert root_attrs[SpanAttributes.OUTPUT] == "hello"
        assert root_attrs[SpanAttributes.COMPACTED] is True
        assert root_attrs[SpanAttributes.SESSION_ID] == "conv-1"


class TestAddSpanEvent:
    """Tests for add_span_event function."""

    def test_add_event_without_attributes(self, otel: OtelFixture) -> None:
        """Test adding an event without additional attributes."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            add_span_event(span, SpanEvents.VALIDATION_COMPLETED)

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 1
        assert events[0].name == SpanEvents.VALIDATION_COMPLETED
        assert events[0].attributes == {}

    def test_add_event_with_attributes(self, otel: OtelFixture) -> None:
        """Test adding an event with additional attributes."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            add_span_event(
                span,
                SpanEvents.SHIELD_REJECTED,
                {
                    "shield.id": "test-shield",
                    "shield.categories": "violence,hate",
                },
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 1
        assert events[0].name == SpanEvents.SHIELD_REJECTED
        assert events[0].attributes["shield.id"] == "test-shield"
        assert events[0].attributes["shield.categories"] == "violence,hate"

    def test_add_multiple_events(self, otel: OtelFixture) -> None:
        """Test adding multiple events to a span."""
        tracer, exporter = otel
        with tracer.start_as_current_span("test_span") as span:
            add_span_event(span, SpanEvents.LLM_INFERENCE_STARTED)
            add_span_event(
                span, SpanEvents.RAG_RETRIEVAL_COMPLETED, {"rag.chunks.count": 5}
            )
            add_span_event(span, SpanEvents.LLM_INFERENCE_COMPLETED)

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 3
        assert events[0].name == SpanEvents.LLM_INFERENCE_STARTED
        assert events[1].name == SpanEvents.RAG_RETRIEVAL_COMPLETED
        assert events[1].attributes["rag.chunks.count"] == 5
        assert events[2].name == SpanEvents.LLM_INFERENCE_COMPLETED


class TestRecordException:
    """Tests for record_exception function."""

    def test_record_exception_basic(self, otel: OtelFixture) -> None:
        """Test recording a basic exception on a span."""
        tracer, exporter = otel
        test_exception = ValueError("Test error message")

        with tracer.start_as_current_span("test_span") as span:
            record_exception(span, test_exception)

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 1
        assert events[0].name == "exception"
        assert events[0].attributes["exception.type"] == "ValueError"
        assert events[0].attributes["exception.message"] == "Test error message"
        assert "exception.stacktrace" in events[0].attributes

    def test_record_exception_with_custom_attributes(self, otel: OtelFixture) -> None:
        """Test recording an exception with custom attributes."""
        tracer, exporter = otel
        test_exception = RuntimeError("Runtime error")

        with tracer.start_as_current_span("test_span") as span:
            record_exception(
                span,
                test_exception,
                {SpanAttributes.RESPONSE_ERROR: "quota_check"},
            )

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 1
        assert events[0].name == "exception"
        assert events[0].attributes["exception.type"] == "RuntimeError"
        assert events[0].attributes[SpanAttributes.RESPONSE_ERROR] == "quota_check"

    def test_record_multiple_exceptions(self, otel: OtelFixture) -> None:
        """Test recording multiple exceptions on a span."""
        tracer, exporter = otel

        with tracer.start_as_current_span("test_span") as span:
            record_exception(span, ValueError("First error"))
            record_exception(span, RuntimeError("Second error"))

        spans = exporter.get_finished_spans()
        assert len(spans) == 1
        events = spans[0].events
        assert len(events) == 2
        assert events[0].attributes["exception.type"] == "ValueError"
        assert events[0].attributes["exception.message"] == "First error"
        assert events[1].attributes["exception.type"] == "RuntimeError"
        assert events[1].attributes["exception.message"] == "Second error"
