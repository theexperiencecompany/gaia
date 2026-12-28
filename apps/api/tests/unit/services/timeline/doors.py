"""Catches what a service tells the timeline, call by call, before any store: exact arguments, in order."""

from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from types import ModuleType
from unittest.mock import patch

Call = tuple[str, tuple[object, ...]]
_WRITERS = ("start", "end", "end_open", "tell")


@contextmanager
def calls_to_writer(service: ModuleType) -> Generator[list[Call]]:
    """Record every writer call service makes, as (function, arguments)."""
    calls: list[Call] = []

    def recording(name: str) -> object:
        async def record(*arguments: object) -> None:
            calls.append((name, arguments))

        return record

    with ExitStack() as patches:
        for name in _WRITERS:
            if hasattr(service, name):
                patches.enter_context(patch.object(service, name, recording(name)))
        yield calls
