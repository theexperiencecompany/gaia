"""A model in its own process: calls from many threads, errors, and a process that dies."""

from collections.abc import Callable, Iterator
from concurrent.futures import Future
import ctypes
import io
import json
from pathlib import Path
import platform
import sys
import threading
from unittest.mock import MagicMock

import psutil
import pytest

from app.constants.memory import MODEL_PROCESS_THREADS
from app.embeddings import model_process, model_serving
from app.embeddings.model_process import ModelProcess, ModelProcessError
from app.utils.concurrency import ContextThreadPoolExecutor
from tests.unit.embeddings import scripted_model

API_DIR = Path(__file__).parents[3]
MODEL = [sys.executable, scripted_model.__file__]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModelProcess]:
    # As the image sets it: the script runs by path, so the app is not found beside it.
    monkeypatch.setenv("PYTHONPATH", str(API_DIR))
    process = ModelProcess("test", lambda: MODEL)
    yield process
    running = process._running
    if running is not None and running._process.stdin is not None:
        running._process.stdin.close()
        running._process.wait(8)


def _call(model: ModelProcess, payload: object) -> Future[object]:
    """Call on a thread of its own, which a call that never returns cannot keep the test run alive with."""
    answer: Future[object] = Future()

    def run() -> None:
        try:
            answer.set_result(model.call(payload))
        except ModelProcessError as error:
            answer.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    return answer


@pytest.mark.unit
@pytest.mark.timeout(10)
class TestAModelProcess:
    def test_each_caller_gets_its_own_answer_from_one_process(self, model: ModelProcess) -> None:
        payloads = [{"text": f"é line\n{number}"} for number in range(50)]

        calls = [_call(model, payload) for payload in payloads]

        assert [call.result(8) for call in calls] == payloads
        assert model.call("pid") == model.call("pid")

    def test_a_slow_call_does_not_hold_up_the_next(self, model: ModelProcess) -> None:
        slow = _call(model, "wait")

        assert _call(model, "release").result(8) == "released"
        assert slow.result(8) == "waited"

    def test_the_models_error_reaches_only_its_caller(self, model: ModelProcess) -> None:
        with pytest.raises(ModelProcessError, match="^ValueError: too long$"):
            model.call("refuse")

        assert model.call("still here") == "still here"

    def test_it_runs_where_the_app_is_found_wherever_the_api_was_started(
        self, model: ModelProcess, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.chdir(tmp_path)

        assert model.call("folder") == str(API_DIR.resolve())

    def test_a_call_that_reaches_a_process_already_gone_fails(self, model: ModelProcess) -> None:
        model.call("pid")
        running = model._running
        assert running is not None
        with pytest.raises(ModelProcessError):
            model.call("die")
        assert running._ended.wait(8)

        with pytest.raises(ModelProcessError, match="^the test process ended before it"):
            running.send("too late").result(8)

    def test_a_call_written_as_the_process_dies_fails(self, model: ModelProcess) -> None:
        """The pipe breaks before the reader has noticed the end."""
        model.call("pid")
        running = model._running
        assert running is not None
        pipe, broken = running._process.stdin, MagicMock()
        broken.write.side_effect = BrokenPipeError
        running._process.stdin = broken

        too_late = running.send("too late")
        assert pipe is not None
        pipe.close()

        with pytest.raises(ModelProcessError):
            too_late.result(8)

    def test_the_api_can_exit_while_a_model_waits(self, model: ModelProcess) -> None:
        """Python joins every thread that is not a daemon before it exits."""
        before = set(threading.enumerate())

        model.call("pid")

        started = set(threading.enumerate()) - before
        assert [thread.daemon for thread in started] == [True]

    def test_its_start_and_its_end_are_logged(
        self, model: ModelProcess, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = MagicMock()
        monkeypatch.setattr(model_process, "log", log)
        with pytest.raises(ModelProcessError):
            model.call("die")

        ready, ended = log.info.call_args.kwargs, log.error.call_args.kwargs
        assert ready["model_process"] == "test"
        assert 0 <= ready["duration_s"] < 5
        assert ended == {"model_process": "test", "exit_code": 3, "unanswered": 1}

    def test_a_dead_process_fails_its_calls_and_the_next_call_starts_another(
        self, model: ModelProcess
    ) -> None:
        first = model.call("pid")
        waiting = _call(model, "wait")
        with pytest.raises(ModelProcessError, match="^the test process ended before it"):
            model.call("die")
        with pytest.raises(ModelProcessError):
            waiting.result(8)

        assert model.call("pid") != first

    def test_the_process_ends_with_the_api(self, model: ModelProcess) -> None:
        pid = model.call("pid")
        assert isinstance(pid, int)
        running = model._running
        assert running is not None
        assert running._process.stdin is not None
        running._process.stdin.close()

        assert running._process.wait(timeout=20) == 0

    def test_idle_process_exits_cleanly_and_respawns_on_next_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PYTHONPATH", str(API_DIR))
        log = MagicMock()
        monkeypatch.setattr(model_process, "log", log)
        process = ModelProcess("test", lambda: MODEL, idle_timeout_s=0.15)
        try:
            first_pid = process.call("pid")
            first_running = process._running
            assert first_running is not None
            timer = first_running._idle_timer
            assert timer is not None
            assert timer.daemon is True

            assert first_running._ended.wait(5)
            assert first_running._process.wait(5) == 0
            assert first_running.ended is True

            # Wait until reader thread finishes logging clean idle shutdown.
            deadline = 50
            while log.info.call_count < 2 and deadline > 0:
                threading.Event().wait(0.02)
                deadline -= 1

            log.error.assert_not_called()
            stop_call = log.info.call_args_list[-1]
            assert "idle timeout" in stop_call.args[0]
            assert stop_call.kwargs == {"model_process": "test"}

            second_pid = process.call("pid")
            assert second_pid != first_pid
        finally:
            running = process._running
            if running is not None and running._process.stdin is not None:
                running._process.stdin.close()
                running._process.wait(8)

    def test_in_flight_call_cancels_and_defers_idle_shutdown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PYTHONPATH", str(API_DIR))
        process = ModelProcess("test", lambda: MODEL, idle_timeout_s=0.2)
        try:
            first_pid = process.call("pid")
            running = process._running
            assert running is not None
            assert running.send("echo").result(8) == "echo"
            # send() registers the call synchronously before returning, so "wait" is guaranteed in _waiting.
            slow = running.send("wait")
            # A second call settling while `slow` is still waiting must not arm the idle timer.
            assert process.call("still busy") == "still busy"
            assert running._idle_timer is None
            # Sleep longer than the idle timeout while a call is in flight.
            threading.Event().wait(0.35)
            assert not running.ended
            assert _call(process, "release").result(8) == "released"
            assert slow.result(8) == "waited"
            assert process.call("pid") == first_pid
        finally:
            running = process._running
            if running is not None and running._process.stdin is not None:
                running._process.stdin.close()
                running._process.wait(8)

    def test_idle_close_skips_when_a_call_is_waiting_and_respawns_after_idle_close(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PYTHONPATH", str(API_DIR))
        process = ModelProcess("test", lambda: MODEL, idle_timeout_s=60.0)
        try:
            first_pid = process.call("pid")
            running = process._running
            assert running is not None
            stale_timer = running._idle_timer
            assert stale_timer is not None

            # While a call is waiting (registered synchronously via send()), the timer is cleared
            # so a late callback from the canceled timer is a no-op.
            slow = running.send("wait")
            assert running._idle_timer is None
            running._close_if_idle(stale_timer)
            assert not running.ended
            assert _call(process, "release").result(8) == "released"
            assert slow.result(8) == "waited"

            # A stale timer callback from before the call must not close the worker or clear the new timer.
            new_timer = running._idle_timer
            assert new_timer is not None
            running._close_if_idle(stale_timer)
            assert not running.ended
            assert running._idle_timer is new_timer

            # Once idle with the active timer, _close_if_idle marks the process closed:
            # try_send returns None, send fails cleanly, and ModelProcess.call respawns a fresh worker.
            original_try_send = running.try_send
            calls_seen = 0

            def raced_try_send(payload: object) -> Future[object] | None:
                nonlocal calls_seen
                calls_seen += 1
                active = running._idle_timer
                assert active is not None
                running._close_if_idle(active)
                return original_try_send(payload)

            monkeypatch.setattr(running, "try_send", raced_try_send)
            second_pid = process.call("pid")
            monkeypatch.setattr(running, "try_send", original_try_send)
            assert calls_seen == 1
            assert running.ended is True
            assert running.try_send("pid") is None
            with pytest.raises(ModelProcessError, match="^the test process ended before it"):
                running.send("pid").result(8)
            assert second_pid != first_pid
        finally:
            running = process._running
            if running is not None and running._process.stdin is not None:
                running._process.stdin.close()
                running._process.wait(8)

    def test_idle_close_ignores_broken_pipe_on_stdin_close(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PYTHONPATH", str(API_DIR))
        process = ModelProcess("test", lambda: MODEL, idle_timeout_s=60.0)
        try:
            process.call("pid")
            running = process._running
            assert running is not None
            real_stdin = running._process.stdin
            assert real_stdin is not None
            broken = MagicMock()
            broken.close.side_effect = BrokenPipeError("child already exited")
            running._process.stdin = broken

            active = running._idle_timer
            assert active is not None
            running._close_if_idle(active)

            assert running.ended is True
            broken.close.assert_called_once_with()
            real_stdin.close()
            running._process.wait(8)
        finally:
            running = process._running
            if running is not None and running._process.poll() is None:
                running._process.kill()
                running._process.wait(8)

    def test_nonzero_exit_after_idle_flag_still_logs_error(
        self, model: ModelProcess, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = MagicMock()
        monkeypatch.setattr(model_process, "log", log)
        model.call("pid")
        running = model._running
        assert running is not None
        running._closing_idle.set()
        running._process.kill()
        assert running._ended.wait(5)
        deadline = 50
        while log.error.call_count < 1 and deadline > 0:
            threading.Event().wait(0.02)
            deadline -= 1
        assert log.error.call_count == 1
        assert log.error.call_args.kwargs["exit_code"] != 0


@pytest.mark.unit
def test_what_a_model_process_says_on_the_wire(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ready once, after handing back what the load freed; then a reply to every request."""
    did: list[str] = []
    calls = [{"id": 1, "payload": "é"}, {"id": 2, "payload": ""}, {"id": 3, "payload": [1.5]}]
    wire = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(c) + "\n" for c in calls)))
    monkeypatch.setattr(sys, "stdout", wire)
    monkeypatch.setattr(model_serving, "return_freed_memory", lambda: did.append("returned"))
    pools: list[int] = []

    def pool(workers: int) -> ContextThreadPoolExecutor:
        pools.append(workers)
        return ContextThreadPoolExecutor(workers)

    monkeypatch.setattr(model_serving, "ContextThreadPoolExecutor", pool)

    def load() -> Callable[[object], object]:
        did.append("loaded")
        return answer

    def answer(payload: object) -> object:
        if not payload:
            raise ValueError("empty")
        return payload

    model_serving.serve(load)

    ready, *replies = [json.loads(line) for line in wire.getvalue().splitlines()]
    assert did == ["loaded", "returned"]
    assert pools == [MODEL_PROCESS_THREADS]
    assert list(ready) == ["loaded_s"]
    assert 0 <= ready["loaded_s"] < 5
    assert sorted(replies, key=lambda reply: reply["id"]) == [
        {"id": 1, "result": "é"},
        {"id": 2, "error": "ValueError: empty"},
        {"id": 3, "result": [1.5]},
    ]


@pytest.mark.unit
@pytest.mark.skipif(platform.libc_ver()[0] != "glibc", reason="only glibc keeps freed memory")
def test_memory_freed_under_a_block_still_in_use_goes_back_to_the_system() -> None:
    libc = ctypes.CDLL(None)
    libc.malloc.restype, libc.malloc.argtypes = ctypes.c_void_p, [ctypes.c_size_t]
    libc.free.argtypes = [ctypes.c_void_p]
    size, count = 100_000, 1_000
    blocks = [libc.malloc(size) for _ in range(count)]
    for block in blocks:
        ctypes.memset(block, 1, size)
    for block in blocks[:-1]:
        libc.free(block)
    held = psutil.Process().memory_info().rss

    model_serving.return_freed_memory()

    returned = held - psutil.Process().memory_info().rss
    libc.free(blocks[-1])
    assert returned > size * count / 2
