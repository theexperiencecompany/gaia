"""An event-loop clock only the test moves, for a deadline that must pass at a chosen moment.

A short real deadline measures the machine: on a loaded runner it fires before the work the test
expects to come first.
"""

import asyncio

import pytest


class LoopClock:
    """The running loop's clock, stopped until move()."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        self._now = loop.time()
        monkeypatch.setattr(loop, "time", lambda: self._now)

    def move(self, seconds: float) -> None:
        """Let this much time pass: every timer due by then fires on the loop's next turn."""
        self._now += seconds
