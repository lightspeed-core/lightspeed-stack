"""Simple tests for Responses message content to agent prompt mapping."""

import base64

from pydantic_ai.messages import (
    BinaryContent,
    DocumentUrl,
    ImageUrl,
    ModelRequest,
    TextContent,
    UserPromptPart,
)

from responses.models.content import (
    InputFilePart,
    InputImagePart,
    InputTextPart,
    RefusalPart,
)
from responses.models.items import FunctionToolCallOutput, ResponseMessage
from responses.prompt import prompt_from_input, run_input_from_response_input
from responses.prompt.content import text_from_message_content, user_content_from_part
from tests.unit.responses.prompt.helpers import function_call, user


def test_string_input_matches_user_message_list() -> None:
    """A string input is the same prompt as one user message."""
    as_string = run_input_from_response_input("restart sshd")
    as_list = run_input_from_response_input([user("restart sshd")])
    assert as_string.prompt == as_list.prompt == "restart sshd"
    assert as_string.message_history == as_list.message_history == []


def test_last_user_message_is_the_prompt() -> None:
    """Earlier user turns are history; only the last is the prompt."""
    run_input = run_input_from_response_input([user("hello"), user("again")])
    assert run_input.prompt == "again"
    assert len(run_input.message_history) == 1
    first = run_input.message_history[0]
    assert isinstance(first, ModelRequest)
    part = first.parts[0]
    assert isinstance(part, UserPromptPart)
    assert part.content == "hello"


def test_text_parts_join_and_empty_parts_drop() -> None:
    """Several text parts collapse; empty parts are omitted."""
    prompt = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputTextPart(text="first"),
                    InputTextPart(text=""),
                    InputTextPart(text="second"),
                ],
            )
        ]
    )
    assert prompt == "first\n\nsecond"


def test_multimodal_user_prompt_keeps_structured_parts() -> None:
    """Text plus an image URL stays a multimodal prompt list."""
    prompt = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputTextPart(text="look"),
                    InputImagePart(image_url="https://example.com/a.png"),
                ],
            )
        ]
    )
    assert isinstance(prompt, list)
    assert prompt[0] == TextContent(content="look")
    assert isinstance(prompt[1], ImageUrl)
    assert prompt[1].url == "https://example.com/a.png"


def test_multimodal_prompt_from_trailing_user_only() -> None:
    """The current prompt may be multimodal when the last user message is."""
    run_input = run_input_from_response_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputTextPart(text="look"),
                    InputImagePart(image_url="https://example.com/a.png"),
                ],
            )
        ]
    )
    assert isinstance(run_input.prompt, list)
    assert len(run_input.prompt) == 2
    assert isinstance(run_input.prompt[1], ImageUrl)


def test_file_url_and_unmappable_file_id() -> None:
    """File URLs map; provider file ids drop and keep nearby text."""
    with_url = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputTextPart(text="read"),
                    InputFilePart(
                        file_url="https://example.com/notes.pdf", filename="notes.pdf"
                    ),
                ],
            )
        ]
    )
    assert isinstance(with_url, list)
    assert isinstance(with_url[1], DocumentUrl)
    assert with_url[1].url == "https://example.com/notes.pdf"
    assert with_url[0] == TextContent(content="read")

    from_url = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputFilePart(
                        file_url="https://example.com/report.pdf", filename="report"
                    ),
                ],
            )
        ]
    )
    assert isinstance(from_url, list)
    doc = from_url[0]
    assert isinstance(doc, DocumentUrl)
    assert doc.media_type == "application/pdf"

    dropped = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputTextPart(text="look"),
                    InputImagePart(file_id="file_1"),
                ],
            )
        ]
    )
    assert dropped == "look"


def test_non_user_tail_leaves_empty_prompt() -> None:
    """When the last item is not a user message, there is no current prompt."""
    tail_output = run_input_from_response_input(
        [user("q"), function_call(), FunctionToolCallOutput(call_id="c1", output="ok")]
    )
    assert tail_output.prompt is None
    assert (
        prompt_from_input([FunctionToolCallOutput(call_id="c1", output="ok")]) is None
    )
    assert prompt_from_input([user("question")]) == "question"


def test_refusal_part_maps_to_text_content() -> None:
    """Structured refusal parts map to plain text like other text-like output parts."""
    prompt = prompt_from_input(
        [ResponseMessage(role="user", content=[RefusalPart(refusal="not allowed")])]
    )
    assert prompt == "not allowed"
    mapped = user_content_from_part(RefusalPart(refusal=""))
    assert mapped is None


def test_text_from_multimodal_content_keeps_text_only() -> None:
    """Joining message content for system text drops non-text parts."""
    joined = text_from_message_content(
        [
            InputTextPart(text="line"),
            InputImagePart(image_url="https://example.com/a.png"),
        ]
    )
    assert joined == "line"


def test_inline_file_base64_and_data_uri() -> None:
    """Inline file payloads decode to binary content with a guessed media type."""
    payload = base64.b64encode(b"payload").decode()
    from_base64 = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputFilePart(file_data=payload, filename="notes.txt"),
                ],
            )
        ]
    )
    assert isinstance(from_base64, list)
    assert isinstance(from_base64[0], BinaryContent)
    assert from_base64[0].data == b"payload"
    assert from_base64[0].media_type == "text/plain"

    from_uri = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[
                    InputFilePart(
                        file_data="data:text/plain;base64,cGF5bG9hZA==",
                        filename="ignore",
                    ),
                ],
            )
        ]
    )
    assert isinstance(from_uri, list)
    assert isinstance(from_uri[0], BinaryContent)
    assert from_uri[0].data == b"payload"

    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[InputFilePart(file_data="not-base64!!!", filename="x")],
                )
            ]
        )
        is None
    )


def test_data_uri_image_sets_media_type() -> None:
    """Data URI images decode to binary content with the URI media type."""
    gif_data_uri = (
        "data:image/gif;base64,"
        "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
    )
    prompt = prompt_from_input(
        [
            ResponseMessage(
                role="user",
                content=[InputImagePart(image_url=gif_data_uri)],
            )
        ]
    )
    assert isinstance(prompt, list)
    assert isinstance(prompt[0], BinaryContent)
    assert prompt[0].media_type == "image/gif"


def test_only_unmappable_parts_yield_empty_prompt() -> None:
    """When every part is dropped there is no agent run prompt."""
    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[
                        InputTextPart(text=""),
                        InputImagePart(file_id="file_only"),
                    ],
                )
            ]
        )
        is None
    )


def test_file_part_without_payload_is_dropped() -> None:
    """A file part with only metadata does not add prompt content."""
    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[InputFilePart(filename="orphan.pdf")],
                )
            ]
        )
        is None
    )


def test_invalid_inline_file_data_is_dropped() -> None:
    """Malformed data URIs and base64 do not produce binary prompt parts."""
    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[InputFilePart(file_data="data:invalid", filename="x")],
                )
            ]
        )
        is None
    )
    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[InputFilePart(file_data="é", filename="x")],
                )
            ]
        )
        is None
    )
    assert (
        prompt_from_input(
            [
                ResponseMessage(
                    role="user",
                    content=[
                        InputFilePart(file_data=base64.b64encode(b"no-name").decode()),
                    ],
                )
            ]
        )
        is None
    )
