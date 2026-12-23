"""Finding the processes that run one session's pages, from an engine's trace."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.browser_host.cdp_mux import CdpCommandError
from app.browser_host.engine import Engine
from app.browser_host.page_processes import session_page_processes
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit


class _TracingMux(FakeMux):
    """A root connection whose trace of a page names the processes given for it."""

    def __init__(self, pages: dict[str, tuple[str, list[int]]]) -> None:
        super().__init__(
            {
                "Target.getTargets": {
                    "targetInfos": [
                        {"targetId": target, "type": "page", "browserContextId": context}
                        for target, (context, _) in pages.items()
                    ]
                    + [{"targetId": "sw", "type": "service_worker", "browserContextId": "mine"}]
                }
            }
        )
        self._pages = pages
        self._attached_to: dict[str, str] = {}
        self.tracing = 0
        self.most_at_once = 0
        self.traced: list[str] = []

    async def attach(self, target_id: str, owner: Any) -> str:
        session = await super().attach(target_id, owner)
        self._attached_to[session] = target_id
        return session

    async def send_raw(
        self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        reply = await super().send_raw(method, params, session_id)
        if method == "Tracing.start":
            self.tracing += 1
            self.most_at_once = max(self.most_at_once, self.tracing)
            await asyncio.sleep(0)
        if method == "Tracing.end" and session_id is not None:
            self.tracing -= 1
            target = self._attached_to[session_id]
            self.traced.append(target)
            frames = [{"processId": pid, "url": "https://x"} for pid in self._pages[target][1]]
            self.emit(
                {
                    "method": "Tracing.dataCollected",
                    "sessionId": session_id,
                    "params": {
                        "value": [
                            {"name": "Other", "args": {"data": {"frames": [{"processId": 1}]}}},
                            {"name": "NoData", "args": {}},
                            {
                                "name": "TracingStartedInBrowser",
                                "args": {"data": {"frames": frames}},
                            },
                        ]
                    },
                },
                {"method": "Tracing.tracingComplete", "sessionId": session_id, "params": {}},
            )
        return reply


def _engine(mux: FakeMux) -> Engine:
    return cast(
        Engine,
        SimpleNamespace(
            root_mux=mux, tracing=asyncio.Lock(), proc=SimpleNamespace(pid=os.getpid())
        ),
    )


@pytest.fixture
def children() -> Iterator[dict[str, int]]:
    """Two renderers and one other child of this process, standing in for the engine's."""
    code = [sys.executable, "-c", "import time; time.sleep(60)"]
    procs = {
        "renderer": subprocess.Popen([*code, "--type=renderer"]),
        "frame": subprocess.Popen([*code, "--type=renderer --lang=en"]),
        "utility": subprocess.Popen([*code, "--type=utility"]),
    }
    yield {name: proc.pid for name, proc in procs.items()}
    for proc in procs.values():
        proc.kill()
        proc.wait()


async def test_a_sessions_processes_are_every_page_and_frame_of_its_context_alone(
    children: dict[str, int],
) -> None:
    mux = _TracingMux(
        {
            "p1": ("mine", [children["renderer"]]),
            "p2": ("mine", [children["frame"]]),
            "p3": ("theirs", [children["utility"]]),
        }
    )

    found = await session_page_processes(_engine(mux), "mine")

    assert {process.pid for process in found} == {children["renderer"], children["frame"]}
    assert mux.traced == ["p1", "p2"]
    assert mux.detached == mux.attached


async def test_a_forged_frame_list_cannot_name_a_process_that_is_not_a_page(
    children: dict[str, int],
) -> None:
    mux = _TracingMux({"p1": ("mine", [children["utility"], os.getpid(), os.getppid(), 999_999])})

    assert await session_page_processes(_engine(mux), "mine") == []


async def test_an_engine_runs_one_trace_at_a_time(children: dict[str, int]) -> None:
    mux = _TracingMux({"p1": ("a", [children["renderer"]]), "p2": ("b", [children["frame"]])})
    engine = _engine(mux)

    await asyncio.gather(session_page_processes(engine, "a"), session_page_processes(engine, "b"))

    assert mux.most_at_once == 1


async def test_a_trace_that_fails_still_lets_the_page_go() -> None:
    class _Refuses(_TracingMux):
        async def send_raw(
            self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None
        ) -> dict[str, Any]:
            if method == "Tracing.start":
                raise CdpCommandError({"message": "Tracing has already been started"})
            return await super().send_raw(method, params, session_id)

    mux = _Refuses({"p1": ("mine", [])})

    with pytest.raises(CdpCommandError):
        await session_page_processes(_engine(mux), "mine")
    assert mux.detached == mux.attached != []
