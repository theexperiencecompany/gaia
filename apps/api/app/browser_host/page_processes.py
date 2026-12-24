"""Which of the engine's processes run one session's pages.

Chromium gives every context its own renderers, but CDP never says which. A page does
report how much CPU its own process has used, and the system says the same of every
process, so the one whose clock reads that value on both sides of the answer runs the
page. Only the page asked has to answer: a trace, the other way to tell, waits for every
process of the engine, so lookups queued and pages stayed awake for a minute at 60 users.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
import sys

import psutil

from app.browser_host.cdp_mux import (
    CDP_CALL_TIMEOUT_SECONDS,
    CdpCommandError,
    CdpFrame,
    CdpMux,
    cdp_attach,
    cdp_call,
    cdp_detach,
)
from app.browser_host.cdp_shapes import PerformanceMetrics, TargetList
from app.browser_host.engine import Engine

_PAGE = "page"
_FRAME = "iframe"
# Every match must hold twice in a row: stopping another user's process would freeze their page.
_CHECKS = 2
_MAX_CHECKS = 6
# Both sides read the same kernel counter, so this only covers its rounding as a float.
_ROUNDING_SECONDS = 1e-6


class PageProcessUnknown(RuntimeError):
    """Raised when no process, or more than one, could be the one running a page."""


@dataclass(frozen=True, slots=True)
class _Clocks:
    """CPU seconds a process has used, in all and on its main thread."""

    process: float
    main_thread: float


async def session_page_processes(engine: Engine, context_id: str) -> list[psutil.Process]:
    """Return the renderers running the context's pages and the frames inside them.

    A frame that cannot be told is left out and runs on; a page that cannot raises PageProcessUnknown.
    """
    targets = TargetList.model_validate(await cdp_call(engine.root_mux, "Target.getTargets"))
    mine = [
        target
        for target in targets.target_infos
        if target.type in (_PAGE, _FRAME) and target.browser_context_id == context_id
    ]
    renderers = await asyncio.to_thread(_running_renderers, engine.proc.pid)
    found = await asyncio.gather(
        *(_process_running(engine.root_mux, target.target_id, renderers) for target in mine)
    )
    if any(
        process is None and target.type == _PAGE
        for target, process in zip(mine, found, strict=True)
    ):
        raise PageProcessUnknown(context_id)
    return list({process for process in found if process is not None})


async def _process_running(
    mux: CdpMux, target_id: str, renderers: list[psutil.Process]
) -> psutil.Process | None:
    """Return the one renderer whose clocks match what the target reports; None when none or several do, or it is gone."""
    try:
        session = await cdp_attach(mux, target_id, _discard, timeout=CDP_CALL_TIMEOUT_SECONDS)
    except CdpCommandError:
        return None
    try:
        at_start = await asyncio.to_thread(_clocks_of, renderers)
        # The main thread's time is reported from here on.
        await cdp_call(mux, "Performance.enable", session_id=session)
        candidates = list(at_start)
        for check in range(1, _MAX_CHECKS + 1):
            before = await asyncio.to_thread(_clocks_of, candidates)
            reported = PerformanceMetrics.model_validate(
                await cdp_call(mux, "Performance.getMetrics", session_id=session)
            )
            after = await asyncio.to_thread(_clocks_of, candidates)
            candidates = [
                process
                for process in after
                if process in before
                and before[process].process - _ROUNDING_SECONDS
                <= reported.process_seconds
                <= after[process].process + _ROUNDING_SECONDS
                # Tells apart two processes on the same coarse total: an idle one's thread has not run.
                and reported.main_thread_seconds
                <= after[process].main_thread - at_start[process].main_thread + _ROUNDING_SECONDS
            ]
            if not candidates:
                return None
            if len(candidates) == 1 and check >= _CHECKS:
                return candidates[0]
        return None
    except CdpCommandError:
        return None
    finally:
        with suppress(CdpCommandError):
            await cdp_detach(mux, session, timeout=CDP_CALL_TIMEOUT_SECONDS)


def _running_renderers(engine_pid: int) -> list[psutil.Process]:
    """Return the engine's renderers that could be answering now: a stopped one runs a sleeping page."""
    found: list[psutil.Process] = []
    for child in psutil.Process(engine_pid).children(recursive=True):
        with suppress(psutil.NoSuchProcess):
            # Chromium rewrites its argv into one string, so this looks inside each part.
            if (
                any("--type=renderer" in arg for arg in child.cmdline())
                and child.status() != psutil.STATUS_STOPPED
            ):
                found.append(child)
    return found


def _clocks_of(processes: Iterable[psutil.Process]) -> dict[psutil.Process, _Clocks]:
    """Read the clocks of the processes still alive."""
    clocks: dict[psutil.Process, _Clocks] = {}
    for process in processes:
        with suppress(psutil.NoSuchProcess, FileNotFoundError, ProcessLookupError):
            used = process.cpu_times()
            total = used.user + used.system
            clocks[process] = _Clocks(process=total, main_thread=_main_thread(process.pid, total))
    return clocks


def _main_thread(pid: int, total: float) -> float:
    """Return the main thread's CPU seconds, to the nanosecond; elsewhere than Linux the process's total, never less."""
    if sys.platform != "linux":
        return total
    ran = Path(f"/proc/{pid}/task/{pid}/schedstat").read_text().split()[0]
    return int(ran) / 1e9


def _discard(_frame: CdpFrame) -> None:
    """Swallow the events of a session opened for one lookup."""
