"""Finding the processes that run one session's pages, from the CPU each page says its own has used."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Iterator
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, cast

import psutil
import pytest

from app.browser_host import page_processes
from app.browser_host.cdp_mux import CdpCommandError
from app.browser_host.engine import Engine
from app.browser_host.page_processes import (
    PageProcessUnknown,
    _Clocks,
    _clocks_of,
    _running_renderers,
    session_page_processes,
)
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

#: The kernel counts a process's CPU in steps this long; a thread's to the nanosecond.
_TICK = 0.01
_Pages = dict[str, tuple[str, str, str]]


class _Machine:
    """Renderers with CPU clocks, and the root connection of the engine running them.

    pages maps a target to its type, its context and the renderer running it. Answering
    costs a renderer CPU, as it does Chromium's.
    """

    def __init__(self, used: dict[str, float], pages: _Pages) -> None:
        self.used = dict(used)
        self.main = dict.fromkeys(used, 0.0)
        self.pages = pages
        self.renderers = {name: cast(psutil.Process, name) for name in used}
        self.mux = _PageMux(self)
        #: Runs before each answer, given the renderer answering.
        self.meanwhile: Callable[[str], None] = lambda _answering: None

    def run(self, renderer: str, seconds: float) -> None:
        self.used[renderer] += seconds
        self.main[renderer] += seconds

    def total(self, renderer: str) -> float:
        return round(self.used[renderer] // _TICK) * _TICK

    def clocks(self, processes: Iterable[psutil.Process]) -> dict[psutil.Process, _Clocks]:
        names = [cast(str, process) for process in processes]
        return {
            self.renderers[name]: _Clocks(process=self.total(name), main_thread=self.main[name])
            for name in names
            if name in self.used
        }

    async def find(self, context: str) -> list[str]:
        engine = SimpleNamespace(root_mux=self.mux, proc=SimpleNamespace(pid=1))
        return cast(list[str], await session_page_processes(cast(Engine, engine), context))


class _PageMux(FakeMux):
    def __init__(self, machine: _Machine) -> None:
        super().__init__(
            {
                "Target.getTargets": {
                    "targetInfos": [
                        {"targetId": target, "type": kind, "browserContextId": context}
                        for target, (kind, context, _) in machine.pages.items()
                    ]
                }
            }
        )
        self.machine = machine
        self.gone: set[str] = set()
        self._running: dict[str, str] = {}
        self._enabled_at: dict[str, float] = {}

    async def attach(self, target_id: str, owner: Any) -> str:
        if target_id in self.gone:
            raise CdpCommandError({"message": "No target with given id found"})
        session = await super().attach(target_id, owner)
        self._running[session] = self.machine.pages[target_id][2]
        return session

    async def send_raw(
        self, method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        reply = await super().send_raw(method, params, session_id)
        if session_id is None:
            return reply
        machine, renderer = self.machine, self._running[session_id]
        if method == "Performance.enable":
            machine.run(renderer, 0.0002)
            self._enabled_at[session_id] = machine.main[renderer]
        elif method == "Performance.getMetrics":
            machine.meanwhile(renderer)
            machine.run(renderer, 0.0002)
            reported = {
                "ProcessTime": machine.total(renderer),
                "ThreadTime": machine.main[renderer] - self._enabled_at[session_id],
                "Nodes": 40,
            }
            machine.run(renderer, 0.0001)
            return {"metrics": [{"name": k, "value": v} for k, v in reported.items()]}
        return reply


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> Callable[[dict[str, float], _Pages], _Machine]:
    def build(used: dict[str, float], pages: _Pages) -> _Machine:
        built = _Machine(used, pages)
        monkeypatch.setattr(page_processes, "_clocks_of", built.clocks)
        monkeypatch.setattr(
            page_processes, "_running_renderers", lambda _pid: list(built.renderers.values())
        )
        return built

    return build


async def test_a_sessions_processes_are_every_page_and_frame_of_its_context_alone(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine(
        {"a": 0.5, "b": 0.8, "frame": 0.31, "theirs": 0.9, "worker": 0.2},
        {
            "p1": ("page", "mine", "a"),
            "p2": ("page", "mine", "b"),
            "f1": ("iframe", "mine", "frame"),
            "f2": ("iframe", "mine", "a"),
            "p3": ("page", "theirs", "theirs"),
            "w1": ("service_worker", "mine", "worker"),
        },
    )

    assert sorted(await engine.find("mine")) == ["a", "b", "frame"]
    assert engine.mux.detached
    assert sorted(engine.mux.detached) == sorted(engine.mux.attached)


async def test_an_idle_process_on_the_same_coarse_total_is_not_taken_for_the_page(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine({"page": 0.502, "idle": 0.504}, {"p1": ("page", "mine", "page")})

    assert await engine.find("mine") == ["page"]


async def test_a_busy_lookalike_is_told_apart_once_their_totals_part(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine({"page": 0.502, "busy": 0.502}, {"p1": ("page", "mine", "page")})
    engine.meanwhile = lambda _answering: engine.run("busy", 0.003)

    assert await engine.find("mine") == ["page"]


async def test_a_page_whose_process_cannot_be_told_for_sure_names_none(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine({"page": 0.502, "twin": 0.502}, {"p1": ("page", "mine", "page")})
    engine.meanwhile = lambda _answering: engine.run("twin", 0.0004)

    with pytest.raises(PageProcessUnknown):
        await engine.find("mine")
    assert engine.mux.detached == engine.mux.attached


async def test_a_process_that_matches_only_once_is_not_taken_for_the_page(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine({"page": 0.502, "other": 0.502}, {"p1": ("page", "mine", "page")})
    # The page's own process is not on the list, so whatever is named is wrong.
    del engine.renderers["page"]
    checks: list[str] = []

    def both_run(answering: str) -> None:
        checks.append(answering)
        engine.run("other", 0.001)
        if len(checks) > 1:
            engine.run("page", 0.02)

    engine.meanwhile = both_run

    with pytest.raises(PageProcessUnknown):
        await engine.find("mine")
    assert len(checks) == 2


async def test_a_frame_that_went_away_is_left_out_and_a_page_that_did_is_unknown(
    machine: Callable[..., _Machine],
) -> None:
    engine = machine(
        {"a": 0.5, "frame": 0.31},
        {"p1": ("page", "mine", "a"), "f1": ("iframe", "mine", "frame")},
    )
    engine.mux.gone = {"f1"}
    assert await engine.find("mine") == ["a"]

    engine.mux.gone = {"p1"}
    with pytest.raises(PageProcessUnknown):
        await engine.find("mine")


async def test_lookups_do_not_wait_for_each_other(
    machine: Callable[..., _Machine], monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = machine(
        {"stuck": 0.5, "quick": 0.8},
        {"p1": ("page", "stuck", "stuck"), "p2": ("page", "quick", "quick")},
    )
    released = asyncio.Event()
    answer = engine.mux.send_raw

    async def slow_page(
        method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        if session_id is not None and engine.mux._running.get(session_id) == "stuck":
            await released.wait()
        return await answer(method, params, session_id)

    monkeypatch.setattr(engine.mux, "send_raw", slow_page)
    stuck = asyncio.create_task(engine.find("stuck"))
    async with asyncio.timeout(2):
        assert await engine.find("quick") == ["quick"]
    released.set()
    assert await stuck == ["stuck"]


@pytest.fixture
def children() -> Iterator[dict[str, int]]:
    """Two renderers and one other child of this process, standing in for the engine's."""
    code = [sys.executable, "-c", "import time; time.sleep(60)"]
    procs = {
        "renderer": subprocess.Popen([*code, "--type=renderer --lang=en"]),
        "asleep": subprocess.Popen([*code, "--type=renderer"]),
        "utility": subprocess.Popen([*code, "--type=utility"]),
    }
    psutil.Process(procs["asleep"].pid).suspend()
    yield {name: proc.pid for name, proc in procs.items()}
    for proc in procs.values():
        proc.kill()
        proc.wait()


def test_only_the_engines_running_renderers_are_considered(children: dict[str, int]) -> None:
    assert [p.pid for p in _running_renderers(os.getpid())] == [children["renderer"]]


def test_the_clocks_are_the_systems_own_and_skip_a_process_that_exited() -> None:
    me, gone = psutil.Process(), subprocess.Popen([sys.executable, "-c", "pass"])
    left = psutil.Process(gone.pid)
    before = me.cpu_times()
    gone.wait()

    clocks = _clocks_of([me, left])

    after = me.cpu_times()
    assert list(clocks) == [me]
    assert before.user + before.system <= clocks[me].process <= after.user + after.system
    assert clocks[me].main_thread > 0
