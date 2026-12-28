"""An event-loop clock only the test moves, for a deadline that must pass at a chosen moment.

A short real deadline measures the machine: on a loaded runner it fires before the work the test
expects to come first.
"""

import asyncio
import math
from types import ModuleType, SimpleNamespace

import pytest


class LoopClock:
    """The running loop's clock, stopped until move()."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        loop = asyncio.get_running_loop()
        self._monkeypatch = monkeypatch
        # Floor to an exact integer so `(started + N) - started == N` has no
        # float64 rounding drift when runner uptime crosses a power-of-2 boundary.
        self._now = float(math.floor(loop.time()))
        monkeypatch.setattr(loop, "time", self.now)

    def now(self) -> float:
        return self._now

    def move(self, seconds: float) -> None:
        """Let this much time pass: every timer due by then fires on the loop's next turn."""
        self._now += seconds

    async def pass_by(self, seconds: float) -> None:
        """Return once the test has moved the clock this far: work that takes this long."""
        passed = asyncio.Event()
        asyncio.get_running_loop().call_later(seconds, passed.set)
        await passed.wait()

    def read_by(self, module: ModuleType) -> None:
        """Have module measure time by this clock too."""
        clock = SimpleNamespace(monotonic=self.now, perf_counter=self.now)
        self._monkeypatch.setattr(module, "time", clock)
