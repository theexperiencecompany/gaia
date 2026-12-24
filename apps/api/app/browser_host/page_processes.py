"""Which of the engine's processes run one session's pages.

Chromium gives every context its own renderers, but CDP never says which: only a
trace does, by listing a page's frames with the process each runs in. It is started
and ended at once, on the engine's root connection, so nothing of it reaches the
session's own clients.
"""

from __future__ import annotations

import asyncio

import psutil

from app.browser_host.cdp_mux import CdpFrame, CdpMux, cdp_attach, cdp_call, cdp_detach
from app.browser_host.cdp_shapes import EventHead, TargetList, TraceChunk
from app.browser_host.engine import Engine

_LOOKUP_TIMEOUT_SECONDS = 5.0
_FRAMES_EVENT = "TracingStartedInBrowser"
_TRACE_OPTIONS: CdpFrame = {
    "transferMode": "ReportEvents",
    "traceConfig": {
        "includedCategories": ["disabled-by-default-devtools.timeline"],
        "excludedCategories": ["*"],
    },
}


async def session_page_processes(engine: Engine, context_id: str) -> list[psutil.Process]:
    """Return the renderers running the context's pages and the frames inside them."""
    targets = TargetList.model_validate(
        await cdp_call(engine.root_mux, "Target.getTargets", timeout=_LOOKUP_TIMEOUT_SECONDS)
    )
    pages = [
        target.target_id
        for target in targets.target_infos
        if target.type == "page" and target.browser_context_id == context_id
    ]
    pids: set[int] = set()
    async with engine.tracing:
        for page in pages:
            pids |= await _frame_processes(engine.root_mux, page)
    return await asyncio.to_thread(_renderers_among, engine.proc.pid, pids)


async def _frame_processes(mux: CdpMux, target_id: str) -> set[int]:
    pids: set[int] = set()
    complete = asyncio.Event()

    def sink(frame: CdpFrame) -> None:
        method = EventHead.model_validate(frame).method
        if method == "Tracing.dataCollected":
            events = TraceChunk.model_validate(frame).params.value
            pids.update(
                running.process_id
                for event in events
                if event.name == _FRAMES_EVENT
                for running in event.args.data.frames
            )
        elif method == "Tracing.tracingComplete":
            complete.set()

    session = await cdp_attach(mux, target_id, sink, timeout=_LOOKUP_TIMEOUT_SECONDS)
    # Detaching also ends a trace that was started and never ended.
    try:
        for method, params in (("Tracing.start", _TRACE_OPTIONS), ("Tracing.end", None)):
            await cdp_call(mux, method, params, session_id=session, timeout=_LOOKUP_TIMEOUT_SECONDS)
        await asyncio.wait_for(complete.wait(), _LOOKUP_TIMEOUT_SECONDS)
    finally:
        await cdp_detach(mux, session, timeout=_LOOKUP_TIMEOUT_SECONDS)
    return pids


def _renderers_among(engine_pid: int, pids: set[int]) -> list[psutil.Process]:
    """Keep the engine's own renderers: a page can forge trace events, and must not name another process."""
    found: list[psutil.Process] = []
    for child in psutil.Process(engine_pid).children(recursive=True):
        try:
            # Chromium rewrites its argv into one string, so this looks inside each part.
            if child.pid in pids and any("--type=renderer" in arg for arg in child.cmdline()):
                found.append(child)
        except psutil.NoSuchProcess:
            continue
    return found
