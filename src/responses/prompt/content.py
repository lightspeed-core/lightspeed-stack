"""Map Responses message content to agent user prompt shapes."""

from __future__ import annotations

import base64
import binascii
import mimetypes
from collections.abc import Sequence
from typing import Final, Optional
from urllib.parse import unquote, urlparse

from pydantic_ai.messages import BinaryContent, DocumentUrl, ImageUrl, TextContent

from responses.models.content import (
    InputFilePart,
    InputImagePart,
    InputMessageContent,
    InputTextPart,
    OutputMessageContent,
    OutputTextPart,
    RefusalPart,
)
from responses.models.items import ResponseMessage
from responses.prompt.types import AgentUserPrompt, MappedUserContent

_DATA_URI_PREFIX: Final[str] = "data:"

type MessageContent = (
    str | Sequence[InputMessageContent] | Sequence[OutputMessageContent]
)


def user_content_from_part(
    part: InputMessageContent | OutputMessageContent,
) -> Optional[MappedUserContent]:
    """Map one message content part to structured agent user content.

    Args:
        part: Text, image, file, or refusal part from Responses input.

    Returns:
        Mapped part, or None when it cannot be represented.

    """
    match part:
        case InputTextPart(text=text) | OutputTextPart(text=text):
            return TextContent(content=text) if text else None
        case RefusalPart(refusal=refusal):
            return TextContent(content=refusal) if refusal else None
        case InputImagePart() as image:
            return _image_from_part(image)
        case InputFilePart() as file_part:
            return _file_from_part(file_part)
    return None


def user_prompt_from_message(
    message: Optional[ResponseMessage],
) -> AgentUserPrompt:
    """Map a user message to the current agent run prompt.

    Args:
        message: User message for the current turn when the input ends on one.

    Returns:
        Collapsed text or multimodal prompt content, or an empty string.

    """
    if message is None:
        return ""
    return user_prompt_from_message_content(message.content)


def user_prompt_from_message_content(content: MessageContent) -> AgentUserPrompt:
    """Map message content to an agent prompt.

    Text-only content becomes one string. Mixed text and media stays a list of
    structured parts.

    Args:
        content: Message content from Responses input.

    Returns:
        Collapsed text or multimodal prompt content.

    """
    parts: Sequence[InputMessageContent] | Sequence[OutputMessageContent]
    if isinstance(content, str):
        parts = [InputTextPart(text=content)]
    else:
        parts = content
    converted: list[MappedUserContent] = []
    for part in parts:
        mapped = user_content_from_part(part)
        if mapped is not None:
            converted.append(mapped)
    return _prompt_from_parts(converted)


def text_from_message_content(content: MessageContent) -> str:
    """Join text from message content and drop non-text parts.

    Args:
        content: Message content as a string or part list.

    Returns:
        Combined text.

    """
    prompt = user_prompt_from_message_content(content)
    if isinstance(prompt, str):
        return prompt
    return "\n\n".join(part.content for part in prompt if isinstance(part, TextContent))


def _prompt_from_parts(parts: list[MappedUserContent]) -> AgentUserPrompt:
    """Collapse mapped parts into a string or multimodal prompt list.

    Args:
        parts: Mapped user content in order.

    Returns:
        One string when all parts are text, otherwise the part list.

    """
    if not parts:
        return ""
    texts: list[str] = []
    for part in parts:
        if not isinstance(part, TextContent):
            return parts
        texts.append(part.content)
    return texts[0] if len(texts) == 1 else "\n\n".join(texts)


def _image_from_part(part: InputImagePart) -> Optional[ImageUrl | BinaryContent]:
    """Map an image part that includes a URL or inline data URI.

    Args:
        part: Image part from Responses input.

    Returns:
        Image URL, decoded binary content, or None when only a provider
        file id is set or a data URI cannot be decoded.

    """
    if not part.image_url:
        return None
    if part.image_url.startswith(_DATA_URI_PREFIX):
        try:
            return BinaryContent.from_data_uri(part.image_url)
        except ValueError:
            return None
    return ImageUrl(
        url=part.image_url,
        media_type=_guess_media_type(part.image_url),
    )


def _file_from_part(
    part: InputFilePart,
) -> Optional[BinaryContent | DocumentUrl]:
    """Map a file part from inline data or a URL.

    Args:
        part: File part from Responses input.

    Returns:
        Binary or document content for the agent, or None when unmappable.

    """
    if part.file_data:
        return _binary_from_file_data(part.file_data, part.filename)
    if part.file_url:
        media_type = _document_media_type(part.filename, part.file_url)
        if media_type is not None:
            return DocumentUrl(url=part.file_url, media_type=media_type)
        return DocumentUrl(url=part.file_url)
    return None


def _binary_from_file_data(
    file_data: str, filename: Optional[str]
) -> Optional[BinaryContent]:
    """Decode inline file data from a data URI or base64 string.

    Args:
        file_data: Inline file payload.
        filename: Filename used to guess the media type, when present.

    Returns:
        Decoded binary content, or None when decoding fails or the media
        type cannot be inferred from the filename.

    """
    payload = file_data.strip()
    if payload.startswith(_DATA_URI_PREFIX):
        try:
            return BinaryContent.from_data_uri(payload)
        except ValueError:
            return None
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    media_type = _guess_media_type(filename)
    if media_type is None:
        return None
    return BinaryContent(data=data, media_type=media_type)


def _document_media_type(filename: Optional[str], file_url: str) -> Optional[str]:
    """Guess document MIME type from filename, then from the file URL.

    Args:
        filename: Client-provided filename when present.
        file_url: URL of the document.

    Returns:
        Guessed media type, or None to let Pydantic AI infer from the URL.

    """
    if filename:
        mime = _guess_media_type(filename)
        if mime is not None:
            return mime
    return _guess_media_type(file_url)


def _guess_media_type(locator: Optional[str]) -> Optional[str]:
    """Guess a MIME type from a URL, data URI, or filename.

    Args:
        locator: URL, data URI, or filename.

    Returns:
        Media type string, or None when the type cannot be inferred.

    """
    if not locator:
        return None
    if locator.startswith(_DATA_URI_PREFIX):
        header = locator[len(_DATA_URI_PREFIX) :].split(",", 1)[0]
        media_type = header.split(";", 1)[0].strip()
        return media_type or None
    path = unquote(urlparse(locator).path) or locator
    mime, _ = mimetypes.guess_type(path)
    return mime
