"""Per-run execution timing breakdown: prep, LLM, TTFT, tools, and sandbox acquire.

Complements turn_timings (which measures HTTP ingress up to turn accept). A
request, executor run, or dev invocation opens a scope with begin_run_timings
or run_timings_scope; existing instrumentation sites (LLM accounting, TTFT
callback, tool middleware, sandbox acquire) record into the active contextvar
with zero duplicate timers.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import time


@dataclass(frozen=True, slots=True)
class ToolTimingEntry:
    """One completed tool call's wall duration and outcome."""

    name: str
    duration_ms: float
    failed: bool = False


@dataclass(slots=True)
class ToolTimingRollup:
    """Aggregated timing stats for one tool name within a run."""

    calls: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0
    errors: int = 0

    def to_dict(self) -> dict[str, int | float]:
        """Serialize as a compact JSON-ready dictionary."""
        return {
            "calls": self.calls,
            "total_ms": round(self.total_ms, 1),
            "max_ms": round(self.max_ms, 1),
            "errors": self.errors,
        }


@dataclass(slots=True)
class RunTimings:
    """Execution timing accumulator for one agent turn or run."""

    started: float = field(default_factory=time.perf_counter)
    llm_calls: int = 0
    llm_ms: float = 0.0
    first_llm_ttft_ms: float | None = None
    tools: list[ToolTimingEntry] = field(default_factory=list)
    phases: dict[str, float] = field(default_factory=dict)

    def has_activity(self) -> bool:
        """Return True once at least one LLM call, tool call, or phase was recorded."""
        return bool(self.llm_calls or self.tools or self.phases)

    def add_llm_call(self, duration_ms: float) -> None:
        """Record one completed LLM call's duration in milliseconds."""
        self.llm_calls += 1
        self.llm_ms += max(0.0, duration_ms)

    def add_llm_ttft(self, ttft_ms: float) -> None:
        """Record the first streaming LLM call's time-to-first-token in milliseconds."""
        if self.first_llm_ttft_ms is None and ttft_ms >= 0.0:
            self.first_llm_ttft_ms = round(ttft_ms, 1)

    def add_tool_call(self, tool_name: str, duration_ms: float, *, failed: bool = False) -> None:
        """Record one tool call's duration and error flag."""
        self.tools.append(
            ToolTimingEntry(
                name=tool_name,
                duration_ms=round(max(0.0, duration_ms), 1),
                failed=failed,
            )
        )

    def add_phase(self, phase: str, duration_ms: float) -> None:
        """Accumulate wall milliseconds spent in a named backend phase."""
        self.phases[phase] = self.phases.get(phase, 0.0) + max(0.0, duration_ms)

    def phase_ms(self, phase: str) -> float:
        """Return accumulated milliseconds for one named backend phase, rounded to 0.1ms."""
        return round(self.phases.get(phase, 0.0), 1)

    def tool_rollups(self) -> dict[str, ToolTimingRollup]:
        """Group recorded tool timings by tool name."""
        rollups: dict[str, ToolTimingRollup] = {}
        for entry in self.tools:
            rollup = rollups.setdefault(entry.name, ToolTimingRollup())
            rollup.calls += 1
            rollup.total_ms += entry.duration_ms
            rollup.max_ms = max(rollup.max_ms, entry.duration_ms)
            if entry.failed:
                rollup.errors += 1
        return rollups

    def to_wide_event(self) -> dict[str, object]:
        """Build a compact, structured timing dictionary for wide events and API responses."""
        total_ms = round(max(0.0, (time.perf_counter() - self.started) * 1000.0), 1)
        tool_ms = round(sum(entry.duration_ms for entry in self.tools), 1)
        rollups = self.tool_rollups()
        payload: dict[str, object] = {
            "total_ms": total_ms,
            "prep_ms": self.phase_ms("prep"),
            "llm_ms": round(self.llm_ms, 1),
            "llm_calls": self.llm_calls,
            "first_llm_ttft_ms": self.first_llm_ttft_ms,
            "tool_ms": tool_ms,
            "tool_calls": len(self.tools),
            "sandbox_acquire_ms": self.phase_ms("sandbox_acquire"),
            "by_tool": {name: rollup.to_dict() for name, rollup in rollups.items()},
        }
        return payload


_active_run_timings: ContextVar[RunTimings | None] = ContextVar("run_timings", default=None)


def begin_run_timings(started: float | None = None) -> RunTimings:
    """Bind a fresh RunTimings accumulator to the current async task context."""
    timings = RunTimings(started=time.perf_counter() if started is None else started)
    _active_run_timings.set(timings)
    return timings


@contextmanager
def run_timings_scope(started: float | None = None) -> Generator[RunTimings]:
    """Run a block with a dedicated RunTimings scope and restore any outer scope on exit."""
    timings = RunTimings(started=time.perf_counter() if started is None else started)
    token = _active_run_timings.set(timings)
    try:
        yield timings
    finally:
        _active_run_timings.reset(token)


def current_run_timings() -> RunTimings | None:
    """Return the active RunTimings accumulator, or None outside a tracked run."""
    return _active_run_timings.get()


def record_llm_timing(duration_ms: float) -> None:
    """Record one LLM call duration on the active run, if any."""
    timings = _active_run_timings.get()
    if timings is not None:
        timings.add_llm_call(duration_ms)


def record_llm_ttft(ttft_ms: float) -> None:
    """Record one streaming LLM TTFT sample on the active run, if any."""
    timings = _active_run_timings.get()
    if timings is not None:
        timings.add_llm_ttft(ttft_ms)


def record_tool_timing(tool_name: str, duration_ms: float, *, failed: bool = False) -> None:
    """Record one tool call duration on the active run, if any."""
    timings = _active_run_timings.get()
    if timings is not None:
        timings.add_tool_call(tool_name, duration_ms, failed=failed)


def record_phase_timing(phase: str, duration_ms: float) -> None:
    """Record a backend phase duration (e.g. prep, sandbox_acquire) on the active run."""
    timings = _active_run_timings.get()
    if timings is not None:
        timings.add_phase(phase, duration_ms)


__all__ = [
    "RunTimings",
    "ToolTimingEntry",
    "ToolTimingRollup",
    "begin_run_timings",
    "current_run_timings",
    "record_llm_timing",
    "record_llm_ttft",
    "record_phase_timing",
    "record_tool_timing",
    "run_timings_scope",
]
