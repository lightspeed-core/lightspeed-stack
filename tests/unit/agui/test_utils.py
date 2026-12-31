"""Unit tests for the shared AG-UI helpers."""

from collections.abc import AsyncIterator

from agui.utils import aclose_if_supported


class _Iterable:  # pylint: disable=too-few-public-methods
    """Async iterable without an ``aclose`` method."""

    def __aiter__(self) -> AsyncIterator[int]:
        """Return an empty async iterator."""
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[int]:
        """Yield nothing."""
        items: tuple[int, ...] = ()
        for item in items:
            yield item


async def test_closes_suspended_generator() -> None:
    """A generator suspended at ``yield`` is closed and runs its cleanup."""
    closed = []

    async def stream() -> AsyncIterator[int]:
        """Yield forever, noting when the generator is closed."""
        try:
            while True:
                yield 1
        finally:
            closed.append(True)

    generator = stream()
    await anext(generator)

    await aclose_if_supported(generator)

    assert closed == [True]
    assert generator.ag_frame is None


async def test_closing_finished_generator_is_a_noop() -> None:
    """Closing a generator that already finished does nothing."""

    async def stream() -> AsyncIterator[int]:
        """Yield a single item."""
        yield 1

    generator = stream()
    assert [item async for item in generator] == [1]

    await aclose_if_supported(generator)


async def test_iterable_without_aclose_is_left_alone() -> None:
    """An async iterable with no ``aclose`` method is accepted and ignored."""
    await aclose_if_supported(_Iterable())
