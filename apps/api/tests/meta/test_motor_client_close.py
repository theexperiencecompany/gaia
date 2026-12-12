"""A per-test Motor client is closed with its threads stopped, or the test fails naming the one still running."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from tests import helpers
from tests.helpers import MOTOR_CLIENT_STOP_SECONDS, close_motor_client


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def monotonic(self) -> float:
        return self.now


class _Thread:
    def __init__(self, alive: bool) -> None:
        self.alive = alive

    def is_alive(self) -> bool:
        return self.alive


class _GoneThread:
    """The weakref proxy pymongo holds once its thread has been collected."""

    def is_alive(self) -> bool:
        raise ReferenceError("weakly-referenced object no longer exists")


class _Executor:
    def __init__(self, clock: _Clock, *, takes: float, stops: bool, thread: object = None) -> None:
        self._clock = clock
        self._takes = takes
        self._stops = stops
        self._thread = thread if thread is not None else _Thread(alive=True)
        self.timeouts: list[float] = []

    def join(self, timeout: float) -> None:
        self.timeouts.append(timeout)
        self._clock.now += min(self._takes, timeout)
        if self._stops and self._takes <= timeout and isinstance(self._thread, _Thread):
            self._thread.alive = False

    def __repr__(self) -> str:
        return "<executor>"


def _client(kill: _Executor, monitor: _Executor, rtt: _Executor) -> tuple[Any, list[str]]:
    calls: list[str] = []
    server = SimpleNamespace(
        _monitor=SimpleNamespace(_executor=monitor, _rtt_monitor=SimpleNamespace(_executor=rtt))
    )
    delegate = SimpleNamespace(
        _kill_cursors_executor=kill, _topology=SimpleNamespace(_servers={"a": server})
    )
    return cast(Any, SimpleNamespace(delegate=delegate, close=lambda: calls.append("close"))), calls


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(helpers, "time", SimpleNamespace(monotonic=fake.monotonic))
    return fake


def test_a_client_whose_threads_stop_closes_cleanly(clock: _Clock) -> None:
    executors = (
        _Executor(clock, takes=0.4, stops=True),
        _Executor(clock, takes=0.4, stops=True),
        _Executor(clock, takes=0.4, stops=True),
    )
    client, calls = _client(*executors)

    close_motor_client(client)

    assert calls == ["close"]
    assert all(executor.timeouts for executor in executors)


def test_a_collected_thread_counts_as_stopped(clock: _Clock) -> None:
    gone = _Executor(clock, takes=0.0, stops=False, thread=_GoneThread())
    client, _ = _client(
        gone, _Executor(clock, takes=0.1, stops=True), _Executor(clock, takes=0.1, stops=True)
    )

    close_motor_client(client)


def test_every_thread_shares_one_deadline(clock: _Clock) -> None:
    slow = _Executor(clock, takes=1.5, stops=True)
    later = _Executor(clock, takes=0.2, stops=True)
    last = _Executor(clock, takes=0.2, stops=True)
    client, _ = _client(slow, later, last)

    close_motor_client(client)

    assert slow.timeouts == [MOTOR_CLIENT_STOP_SECONDS]
    assert later.timeouts == [pytest.approx(MOTOR_CLIENT_STOP_SECONDS - 1.5)]
    assert last.timeouts == [pytest.approx(MOTOR_CLIENT_STOP_SECONDS - 1.7)]


def test_a_thread_still_running_after_the_deadline_fails_the_test(clock: _Clock) -> None:
    stuck = _Executor(clock, takes=MOTOR_CLIENT_STOP_SECONDS + 1, stops=False)
    kill = _Executor(clock, takes=0.1, stops=True)
    monitor = _Executor(clock, takes=0.1, stops=True)
    client, _ = _client(kill, monitor, stuck)

    with pytest.raises(RuntimeError, match=r"1 Motor client thread\(s\) still running"):
        close_motor_client(client)
