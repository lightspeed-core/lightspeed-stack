"""Unit tests for pydantic_ai_lightspeed.capabilities.question_validity._capacity module."""

# pylint: disable=protected-access

import pytest
from pydantic import ValidationError
from pydantic_ai import RunContext
from pydantic_ai.exceptions import SkipModelRequest
from pydantic_ai.messages import ImageUrl, ModelResponse, TextContent, TextPart
from pydantic_ai.models.openai import OpenAIResponsesModelSettings
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RequestUsage, RunUsage
from pytest_mock import MockerFixture, MockType

from constants import (
    DEFAULT_INVALID_QUESTION_RESPONSE,
    DEFAULT_MODEL_PROMPT,
)
from models.common.moderation import ShieldModerationBlocked, ShieldModerationPassed
from models.config import (
    QuestionValidityConfig,
)
from pydantic_ai_lightspeed.capabilities.question_validity._capability import (
    SUBJECT_ALLOWED,
    SUBJECT_REJECTED,
    QuestionValidity,
)
from pydantic_ai_lightspeed.capabilities.utils import (
    extract_conversation_id,
    extract_message_str_from_user_content,
)
from utils.blocked_turns import SHIELD_BLOCKED_METADATA_KEY

_MODULE = "pydantic_ai_lightspeed.capabilities.question_validity._capability"


class TestExtractMessageStrFromUserContent:
    """Tests for extract_message_str_from_user_content helper."""

    def test_extracts_plain_strings(self) -> None:
        """Test extraction from a sequence of plain strings."""
        content = ["hello", "world"]
        result = extract_message_str_from_user_content(content)
        assert result == "hello\nworld"

    def test_extracts_text_content(self) -> None:
        """Test extraction from TextContent objects."""
        content = [TextContent(content="first"), TextContent(content="second")]
        result = extract_message_str_from_user_content(content)
        assert result == "first\nsecond"

    def test_mixed_str_and_text_content(self) -> None:
        """Test extraction from a mix of strings and TextContent."""
        content = ["plain", TextContent(content="rich")]
        result = extract_message_str_from_user_content(content)
        assert result == "plain\nrich"

    def test_empty_sequence(self) -> None:
        """Test extraction from an empty sequence."""
        result = extract_message_str_from_user_content([])
        assert result == ""

    def test_single_string(self) -> None:
        """Test extraction from a single-element sequence."""
        result = extract_message_str_from_user_content(["only"])
        assert result == "only"

    def test_sequence_with_non_text_content(self) -> None:
        """Test extraction from a single-element sequence."""
        result = extract_message_str_from_user_content([ImageUrl("fake.png"), "keep"])
        assert result == "keep"


class TestExtractConversationId:
    """Tests for extract_conversation_id helper."""

    def test_extracts_conversation_id(self) -> None:
        """Test extraction when extra_body.conversation is set."""
        model = TestModel(settings={"extra_body": {"conversation": "conv_123"}})

        assert extract_conversation_id(model) == "conv_123"

    def test_returns_none_when_settings_missing(self) -> None:
        """Test that None settings yields None."""
        model = TestModel(settings=None)

        assert extract_conversation_id(model) is None

    def test_returns_none_when_extra_body_missing(self) -> None:
        """Test that missing extra_body yields None."""
        model = TestModel(settings={})

        assert extract_conversation_id(model) is None

    def test_returns_none_when_extra_body_not_dict(self) -> None:
        """Test that a non-dict extra_body yields None instead of raising."""
        model = TestModel(settings={"extra_body": "not-a-dict"})

        assert extract_conversation_id(model) is None

    def test_returns_none_when_conversation_not_string(self) -> None:
        """Test that a non-string conversation value yields None."""
        model = TestModel(settings={"extra_body": {"conversation": 123}})

        assert extract_conversation_id(model) is None

    def test_returns_none_for_non_model_abstract(self, mocker: MockerFixture) -> None:
        """Test that AbstractModel without Model settings yields None."""
        model = mocker.Mock(spec=["model_name", "system"])

        assert extract_conversation_id(model) is None


class TestQuestionValidityConfigInit:
    """Tests for QuestionValidityConfig initialization."""

    def test_default_model_prompt(self) -> None:
        """Test that default model_prompt is used."""
        qv_config = QuestionValidityConfig(model_id="test")

        assert qv_config.model_prompt == DEFAULT_MODEL_PROMPT

    def test_default_invalid_question_response(self) -> None:
        """Test that default invalid_question_response is used."""
        qv_config = QuestionValidityConfig(model_id="test")

        assert qv_config.invalid_question_response == DEFAULT_INVALID_QUESTION_RESPONSE

    def test_custom_model_prompt(self) -> None:
        """Test that custom model_prompt can be provided."""
        qv_config = QuestionValidityConfig(
            model_id="test", model_prompt="custom prompt ${message}"
        )

        assert qv_config.model_prompt == "custom prompt ${message}"

    def test_custom_invalid_response(self) -> None:
        """Test that custom invalid_question_response can be provided."""
        qv_config = QuestionValidityConfig(
            model_id="test", invalid_question_response="Nope!"
        )

        assert qv_config.invalid_question_response == "Nope!"

    def test_missing_model_id_raises_validation_error(self) -> None:
        """Test that model_id is required."""
        with pytest.raises(ValidationError):
            QuestionValidityConfig()  # type: ignore[call-arg]

    def test_unknown_fields_rejected(self) -> None:
        """Test that extra fields are rejected."""
        with pytest.raises(ValidationError):
            QuestionValidityConfig(model_id="test", unknown_field="value")  # type: ignore[call-arg]


class TestQuestionValidityInit:
    """Tests for QuestionValidity dataclass initialization."""

    def test_post_init_wires_client_and_model(self, mocker: MockerFixture) -> None:
        """Test that __post_init__ obtains the client and passes it to from_ogx_client."""
        mock_client = mocker.Mock()
        mock_holder = mocker.patch(f"{_MODULE}.AsyncOgxClientHolder")
        mock_holder.return_value.get_client.return_value = mock_client

        mock_from_client = mocker.patch(
            f"{_MODULE}.OgxResponsesModel.from_ogx_client",
        )

        config = QuestionValidityConfig(model_id="test-model")
        QuestionValidity(config=config)

        mock_holder.return_value.get_client.assert_called_once()
        mock_from_client.assert_called_once_with(
            "test-model",
            mock_client,
            model_settings=OpenAIResponsesModelSettings(openai_store=False),
        )

    def test_model_is_assigned_from_factory(self, mocker: MockerFixture) -> None:
        """Test that the model returned by from_ogx_client is stored."""
        mock_model = mocker.Mock()
        mocker.patch(f"{_MODULE}.AsyncOgxClientHolder")
        mocker.patch(
            f"{_MODULE}.OgxResponsesModel.from_ogx_client",
            return_value=mock_model,
        )
        config = QuestionValidityConfig(model_id="test")

        qv = QuestionValidity(config=config)

        assert qv._model is mock_model


class TestBuildPrompt:
    """Tests for QuestionValidity._build_prompt method."""

    @pytest.fixture(autouse=True)
    def _mock_create_model(self, mocker: MockerFixture) -> None:
        """Mock model creation for all tests."""
        mocker.patch(f"{_MODULE}.AsyncOgxClientHolder")
        mocker.patch(f"{_MODULE}.OgxResponsesModel.from_ogx_client")

    @pytest.fixture(name="question_validity")
    def question_validity_fixture(self) -> QuestionValidity:
        """Create a QuestionValidity instance with a mock model."""
        config = QuestionValidityConfig(model_id="test")
        return QuestionValidity(config=config)

    def test_string_input(self, question_validity: QuestionValidity) -> None:
        """Test prompt building with a plain string input."""
        prompt = question_validity._build_prompt("How do I scale pods?")

        assert "How do I scale pods?" in prompt
        assert SUBJECT_ALLOWED in prompt
        assert SUBJECT_REJECTED in prompt

    def test_none_input(self, question_validity: QuestionValidity) -> None:
        """Test prompt building with None input uses empty string."""
        prompt = question_validity._build_prompt(None)

        assert "Question:\n\nResponse:" in prompt

    def test_sequence_input(self, question_validity: QuestionValidity) -> None:
        """Test prompt building with a sequence of UserContent."""
        content = ["What is a", TextContent(content="deployment?")]

        prompt = question_validity._build_prompt(content)

        assert "What is a\ndeployment?" in prompt

    def test_substitutes_allowed_and_rejected(
        self, question_validity: QuestionValidity
    ) -> None:
        """Test that ALLOWED and REJECTED tokens are substituted."""
        prompt = question_validity._build_prompt("test")

        assert SUBJECT_ALLOWED in prompt
        assert SUBJECT_REJECTED in prompt
        assert "${allowed}" not in prompt
        assert "${rejected}" not in prompt
        assert "${message}" not in prompt

    def test_custom_prompt_template(self) -> None:
        """Test with a custom prompt template."""
        config = QuestionValidityConfig(
            model_id="test",
            model_prompt="Is '${message}' valid? ${allowed}/${rejected}",
        )
        qv = QuestionValidity(config=config)

        prompt = qv._build_prompt("my question")

        assert prompt == f"Is 'my question' valid? {SUBJECT_ALLOWED}/{SUBJECT_REJECTED}"


class TestWrapModelRequest:
    """Tests for QuestionValidity.wrap_model_request method."""

    @pytest.fixture(autouse=True)
    def _mock_create_model(self, mocker: MockerFixture) -> None:
        """Mock model creation for all tests."""
        mocker.patch(f"{_MODULE}.AsyncOgxClientHolder")
        mocker.patch(f"{_MODULE}.OgxResponsesModel.from_ogx_client")

    @pytest.fixture(name="mock_append_turn", autouse=True)
    def mock_append_turn_fixture(self, mocker: MockerFixture) -> MockType:
        """Mock the conversation-persistence call used on rejection."""
        return mocker.patch(
            f"{_MODULE}.append_turn_to_conversation", new_callable=mocker.AsyncMock
        )

    @pytest.fixture(name="mock_ctx")
    def mock_ctx_fixture(self, mocker: MockerFixture) -> RunContext:
        """Create a mock RunContext bound to a model with a conversation ID."""
        ctx = mocker.Mock(spec=RunContext)
        ctx.prompt = "How do I create a pod?"
        ctx.usage = RunUsage()
        ctx.run_step = 1
        ctx.model = TestModel(settings={"extra_body": {"conversation": "conv_test"}})
        return ctx

    @pytest.fixture(name="mock_request_context")
    def mock_request_context_fixture(self, mocker: MockerFixture) -> MockType:
        """Create a dummy ModelRequestContext passed through to the handler."""
        return mocker.Mock()

    @pytest.fixture(name="mock_handler")
    def mock_handler_fixture(self, mocker: MockerFixture) -> MockType:
        """Create a mock WrapModelRequestHandler."""
        handler = mocker.AsyncMock()
        handler.return_value = ModelResponse(parts=[TextPart(content="main answer")])
        return handler

    async def _wrap(
        self,
        qv: QuestionValidity,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> ModelResponse:
        """Call wrap_model_request with the shared fixtures."""
        return await qv.wrap_model_request(
            mock_ctx,
            request_context=mock_request_context,
            handler=mock_handler,
        )

    @pytest.mark.asyncio
    async def test_allowed_question_calls_handler(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that an allowed question proceeds to the handler."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_ALLOWED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_handler.assert_awaited_once_with(mock_request_context)
        assert result == mock_handler.return_value

    @pytest.mark.asyncio
    async def test_rejected_question_raises_skip_model_request(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that a rejected question skips the main model with the refusal."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)

        with pytest.raises(SkipModelRequest) as exc_info:
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_handler.assert_not_awaited()
        assert exc_info.value.response.text == DEFAULT_INVALID_QUESTION_RESPONSE
        assert exc_info.value.response.metadata == {SHIELD_BLOCKED_METADATA_KEY: True}

    @pytest.mark.asyncio
    async def test_rejected_question_persists_turn_to_conversation(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
        mock_append_turn: MockType,
    ) -> None:
        """Test that a rejection appends the user question and refusal to the conversation."""
        mock_client = mocker.Mock()
        mocker.patch(
            f"{_MODULE}.AsyncOgxClientHolder"
        ).return_value.get_client.return_value = mock_client
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest):
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_append_turn.assert_awaited_once_with(
            mock_client,
            "conv_test",
            "How do I create a pod?",
            DEFAULT_INVALID_QUESTION_RESPONSE,
        )

    @pytest.mark.asyncio
    async def test_rejection_skips_persistence_when_conversation_id_missing(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
        mock_append_turn: MockType,
    ) -> None:
        """Test that persistence is skipped (not crashed) without a conversation ID."""
        mock_ctx.model = TestModel(settings={})
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest) as exc_info:
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_append_turn.assert_not_awaited()
        assert exc_info.value.response.text == DEFAULT_INVALID_QUESTION_RESPONSE

    @pytest.mark.asyncio
    async def test_allowed_question_does_not_persist_turn(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
        mock_append_turn: MockType,
    ) -> None:
        """Test that an allowed question does not touch the conversation."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_ALLOWED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_append_turn.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_unexpected_response_treated_as_rejected(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that an unexpected model response is treated as rejection."""
        mock_response = ModelResponse(
            parts=[TextPart(content="I don't understand")],
            usage=RequestUsage(input_tokens=10, output_tokens=5),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest) as exc_info:
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_handler.assert_not_awaited()
        assert exc_info.value.response.text == DEFAULT_INVALID_QUESTION_RESPONSE

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response_text",
        [" ALLOWED", "ALLOWED ", " ALLOWED ", "ALLOWED\n"],
        ids=["leading-space", "trailing-space", "both-spaces", "trailing-newline"],
    )
    async def test_allowed_with_whitespace_still_accepted(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
        response_text: str,
    ) -> None:
        """Test that ALLOWED with surrounding whitespace is still accepted."""
        mock_response = ModelResponse(
            parts=[TextPart(content=response_text)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_handler.assert_awaited_once_with(mock_request_context)
        assert result == mock_handler.return_value

    @pytest.mark.asyncio
    async def test_usage_is_incremented(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that token usage from the validity check is tracked."""
        request_usage = RequestUsage(input_tokens=50, output_tokens=5)
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_ALLOWED)],
            usage=request_usage,
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        assert mock_ctx.usage.input_tokens == 50
        assert mock_ctx.usage.output_tokens == 5

    @pytest.mark.asyncio
    async def test_usage_is_incremented_on_rejection(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that token usage is tracked even when question is rejected."""
        request_usage = RequestUsage(input_tokens=30, output_tokens=2)
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=request_usage,
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest):
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        assert mock_ctx.usage.input_tokens == 30
        assert mock_ctx.usage.output_tokens == 2

    @pytest.mark.asyncio
    async def test_custom_invalid_response(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that a custom rejection message is used when set."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(
            model_id="test", invalid_question_response="Custom rejection."
        )
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest) as exc_info:
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        assert exc_info.value.response.text == "Custom rejection."

    @pytest.mark.asyncio
    async def test_model_request_receives_correct_prompt(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that model_request is called with the built prompt."""
        mock_model_request = mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=ModelResponse(
                parts=[TextPart(content=SUBJECT_ALLOWED)],
                usage=RequestUsage(),
            ),
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        call_kwargs = mock_model_request.call_args
        assert call_kwargs.kwargs["model"] is qv._model
        messages = call_kwargs.kwargs["messages"]
        assert len(messages) == 1
        assert "How do I create a pod?" in str(messages[0])

    @pytest.mark.asyncio
    async def test_wrap_model_request_with_none_prompt(
        self,
        mocker: MockerFixture,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test wrap_model_request when ctx.prompt is None."""
        ctx = mocker.Mock(spec=RunContext)
        ctx.prompt = None
        ctx.usage = RunUsage()
        ctx.run_step = 1
        ctx.model = TestModel(settings={"extra_body": {"conversation": "conv_test"}})

        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(),
        )
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=mock_response,
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        with pytest.raises(SkipModelRequest) as exc_info:
            await self._wrap(qv, ctx, mock_request_context, mock_handler)

        assert exc_info.value.response.text == DEFAULT_INVALID_QUESTION_RESPONSE

    @pytest.mark.asyncio
    async def test_wrap_model_request_propagates_model_request_error(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test that model_request exceptions propagate to the caller."""
        mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            side_effect=RuntimeError("connection failed"),
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)

        with pytest.raises(RuntimeError, match="connection failed"):
            await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_handler.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_wrap_model_request_with_sequence_prompt(
        self,
        mocker: MockerFixture,
        mock_request_context: MockType,
        mock_handler: MockType,
    ) -> None:
        """Test wrap_model_request when ctx.prompt is a Sequence[UserContent]."""
        ctx = mocker.Mock(spec=RunContext)
        ctx.prompt = ["How to", TextContent(content="scale a deployment?")]
        ctx.usage = RunUsage()
        ctx.run_step = 1

        mock_model_request = mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
            return_value=ModelResponse(
                parts=[TextPart(content=SUBJECT_ALLOWED)],
                usage=RequestUsage(),
            ),
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        await self._wrap(qv, ctx, mock_request_context, mock_handler)

        messages = mock_model_request.call_args.kwargs["messages"]
        prompt_str = str(messages[0])
        assert "How to" in prompt_str
        assert "scale a deployment?" in prompt_str

    @pytest.mark.asyncio
    async def test_later_run_step_skips_classification(
        self,
        mocker: MockerFixture,
        mock_ctx: RunContext,
        mock_request_context: MockType,
        mock_handler: MockType,
        mock_append_turn: MockType,
    ) -> None:
        """Test that tool-loop model steps skip the validity classifier."""
        mock_ctx.run_step = 2
        mock_model_request = mocker.patch(
            "pydantic_ai_lightspeed.capabilities.question_validity._capability.model_request",
        )

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await self._wrap(qv, mock_ctx, mock_request_context, mock_handler)

        mock_model_request.assert_not_called()
        mock_handler.assert_awaited_once_with(mock_request_context)
        mock_append_turn.assert_not_awaited()
        assert result == mock_handler.return_value


class TestQuestionValidityRun:
    """Tests for QuestionValidity.run method."""

    @pytest.fixture(autouse=True)
    def _mock_create_model(self, mocker: MockerFixture) -> None:
        """Mock model creation for all tests."""
        mocker.patch(f"{_MODULE}.AsyncOgxClientHolder")
        mocker.patch(f"{_MODULE}.OgxResponsesModel.from_ogx_client")

    @pytest.mark.asyncio
    async def test_run_applies_model_prompt_template(
        self, mocker: MockerFixture
    ) -> None:
        """Test that run() applies model_prompt template before model_request."""
        mock_model_request = mocker.patch(
            f"{_MODULE}.model_request",
            return_value=ModelResponse(
                parts=[TextPart(content=SUBJECT_ALLOWED)],
                usage=RequestUsage(),
            ),
        )

        custom_prompt = "Classify: $message (reply $allowed or $rejected)"
        config = QuestionValidityConfig(
            model_id="test",
            model_prompt=custom_prompt,
        )
        qv = QuestionValidity(config=config)
        await qv.run("How do I create a pod?")

        messages = mock_model_request.call_args.kwargs["messages"]
        prompt_str = str(messages[0])
        assert "Classify: How do I create a pod?" in prompt_str
        assert "reply ALLOWED or REJECTED" in prompt_str

    @pytest.mark.asyncio
    async def test_allowed_returns_passed(self, mocker: MockerFixture) -> None:
        """Test that an allowed response returns ShieldModerationPassed."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_ALLOWED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(f"{_MODULE}.model_request", return_value=mock_response)

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await qv.run("How do I create a pod?")

        assert isinstance(result, ShieldModerationPassed)
        assert result.decision == "passed"

    @pytest.mark.asyncio
    async def test_rejected_returns_blocked(self, mocker: MockerFixture) -> None:
        """Test that a rejected response returns ShieldModerationBlocked."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(f"{_MODULE}.model_request", return_value=mock_response)

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await qv.run("What is the meaning of life?")

        assert isinstance(result, ShieldModerationBlocked)
        assert result.message == DEFAULT_INVALID_QUESTION_RESPONSE
        assert result.moderation_id.startswith("modr-")
        assert result.refusal_response.role == "assistant"
        assert result.refusal_response.content == DEFAULT_INVALID_QUESTION_RESPONSE
        assert result.refusal_response.id == result.moderation_id

    @pytest.mark.asyncio
    async def test_unexpected_response_returns_blocked(
        self, mocker: MockerFixture
    ) -> None:
        """Test that an unexpected model response is treated as blocked."""
        mock_response = ModelResponse(
            parts=[TextPart(content="I don't understand")],
            usage=RequestUsage(input_tokens=10, output_tokens=5),
        )
        mocker.patch(f"{_MODULE}.model_request", return_value=mock_response)

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await qv.run("some input")

        assert isinstance(result, ShieldModerationBlocked)
        assert result.message == DEFAULT_INVALID_QUESTION_RESPONSE

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "response_text",
        [" ALLOWED", "ALLOWED ", " ALLOWED ", "ALLOWED\n"],
        ids=["leading-space", "trailing-space", "both-spaces", "trailing-newline"],
    )
    async def test_allowed_with_whitespace_returns_passed(
        self, mocker: MockerFixture, response_text: str
    ) -> None:
        """Test that ALLOWED with surrounding whitespace still returns passed."""
        mock_response = ModelResponse(
            parts=[TextPart(content=response_text)],
            usage=RequestUsage(input_tokens=10, output_tokens=1),
        )
        mocker.patch(f"{_MODULE}.model_request", return_value=mock_response)

        config = QuestionValidityConfig(model_id="test")
        qv = QuestionValidity(config=config)
        result = await qv.run("How do I scale pods?")

        assert isinstance(result, ShieldModerationPassed)

    @pytest.mark.asyncio
    async def test_custom_invalid_response_message(self, mocker: MockerFixture) -> None:
        """Test that a custom rejection message is used in the blocked result."""
        mock_response = ModelResponse(
            parts=[TextPart(content=SUBJECT_REJECTED)],
            usage=RequestUsage(),
        )
        mocker.patch(f"{_MODULE}.model_request", return_value=mock_response)

        config = QuestionValidityConfig(
            model_id="test", invalid_question_response="Custom rejection."
        )
        qv = QuestionValidity(config=config)
        result = await qv.run("off-topic question")

        assert isinstance(result, ShieldModerationBlocked)
        assert result.message == "Custom rejection."
        assert result.refusal_response.role == "assistant"
        assert result.refusal_response.content == "Custom rejection."
