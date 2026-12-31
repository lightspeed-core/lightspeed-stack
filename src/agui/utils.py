"""Helpers shared by the AG-UI run modules."""

from collections.abc import AsyncIterable, Awaitable, Callable
from typing import Any, Optional


async def aclose_if_supported(stream: AsyncIterable[Any]) -> None:
    """Close an async iterable if it has an ``aclose`` method.

    ``async for`` does not close the iterable it loops over when the loop is
    left early, for example when a wrapping async generator is closed with
    ``GeneratorExit`` at its ``yield``. Call this from a ``finally`` block to
    close the wrapped stream right away rather than when it is
    garbage-collected. Closing a stream that already finished or raised does
    nothing.

    The AG-UI adapter types its event streams as ``AsyncIterator``, which
    does not declare ``aclose``, so the method is looked up rather than
    assumed.

    Parameters:
        stream: The async iterable to close.

    """
    aclose: Optional[Callable[[], Awaitable[None]]] = getattr(stream, "aclose", None)
    if aclose is not None:
        await aclose()
