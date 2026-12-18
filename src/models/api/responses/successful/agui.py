"""Successful response model for the AG-UI streaming endpoint."""

from typing import Any

from pydantic_core import SchemaError

from constants import MEDIA_TYPE_EVENT_STREAM
from models.api.responses.constants import SUCCESSFUL_RESPONSE_DESCRIPTION
from models.api.responses.successful.bases import AbstractSuccessfulResponse


class AGUIResponse(AbstractSuccessfulResponse):
    """Documentation-only model for AG-UI protocol event streams (Server-Sent Events).

    Each SSE ``data:`` line carries one AG-UI event as JSON, discriminated by
    its ``type`` field (``RUN_STARTED``, ``TEXT_MESSAGE_START``,
    ``TEXT_MESSAGE_CONTENT``, ``TEXT_MESSAGE_END``, ``TOOL_CALL_*``,
    ``RUN_FINISHED``, ``RUN_ERROR``, ...). Field names use camelCase as
    defined by the AG-UI protocol.
    """

    @classmethod
    def openapi_response(cls) -> dict[str, Any]:
        """Generate FastAPI response dict for the AG-UI SSE stream with examples.

        Note: This is used for OpenAPI documentation only. The actual endpoint
        returns a StreamingResponse object, not this Pydantic model.

        Returns:
            OpenAPI response definition with a ``text/event-stream`` example.

        Raises:
            SchemaError: If the model does not define an example.

        """
        schema = cls.model_json_schema()
        model_examples = schema.get("examples")
        if not model_examples:
            raise SchemaError(f"Examples not found in {cls.__name__}")
        content = {
            MEDIA_TYPE_EVENT_STREAM: {
                "schema": {"type": "string"},
                "example": model_examples[0],
            }
        }

        return {
            "description": SUCCESSFUL_RESPONSE_DESCRIPTION,
            "content": content,
            # Note: No "model" key since we're not actually serializing this model
        }

    model_config = {
        "json_schema_extra": {
            "examples": [
                (
                    'data: {"type":"RUN_STARTED","timestamp":1764720000000,'
                    '"threadId":"123e4567-e89b-12d3-a456-426614174000",'
                    '"runId":"run-1"}\n\n'
                    'data: {"type":"TEXT_MESSAGE_START","timestamp":1764720000010,'
                    '"messageId":"msg-2"}\n\n'
                    'data: {"type":"TEXT_MESSAGE_CONTENT","timestamp":1764720000011,'
                    '"messageId":"msg-2","delta":"Hello! "}\n\n'
                    'data: {"type":"TEXT_MESSAGE_CONTENT","timestamp":1764720000012,'
                    '"messageId":"msg-2","delta":"How can I "}\n\n'
                    'data: {"type":"TEXT_MESSAGE_CONTENT","timestamp":1764720000013,'
                    '"messageId":"msg-2","delta":"assist you today?"}\n\n'
                    'data: {"type":"TEXT_MESSAGE_END","timestamp":1764720000014,'
                    '"messageId":"msg-2"}\n\n'
                    'data: {"type":"RUN_FINISHED","timestamp":1764720000015,'
                    '"threadId":"123e4567-e89b-12d3-a456-426614174000",'
                    '"runId":"run-1","outcome":{"type":"success"}}\n\n'
                ),
            ]
        }
    }
