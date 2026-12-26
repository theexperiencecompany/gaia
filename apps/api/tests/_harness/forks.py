"""Run the suite in forked workers: load the app and collect once, then fork.

xdist starts each worker as a new interpreter, which loads the app and collects every test
again. On a 4-core runner a slice of 9,522 tests spent 70 s of 102 on that, five times over,
and 34 s on the tests.

pytest -p tests._harness.forks --forks 4. Workers take the next chunk of tests as they free
up. Each gets what an xdist worker does: PYTEST_XDIST_WORKER, worker_id, a tmp_path of its
own and session fixtures of its own. A worker that dies or hangs, or a test nobody reported, fails
the run.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
import gc
import math
from multiprocessing.connection import Connection, Pipe, wait
import os
import signal
import struct
import sys
import time
import traceback
from typing import TYPE_CHECKING, Any, NoReturn, cast
import warnings

from _pytest.capture import CaptureManager
from _pytest.reports import TestReport
from _pytest.tmpdir import TempPathFactory
import pytest

if TYPE_CHECKING:
    from coverage import Coverage

#: A chunk is this share of a worker's tests: big enough to reuse a module's fixtures.
CHUNKS_PER_WORKER = 16
#: Near the end a chunk is this share of what each worker has left, down to one test, so no
#: worker holds a run of slow ones while the others sit idle.
CHUNKS_PER_WORKER_LEFT = 4
#: pytest-timeout stops a test once, so its teardown or its rerun can still hang for good. A worker
#: silent for this many of the longest test's limits is hung.
SILENT_LIMITS = 3
#: A chunk as the shared pipe carries it: its first test's index and how many follow.
CHUNK = struct.Struct("II")


@dataclass(frozen=True)
class Started:
    nodeid: str
    location: tuple[str, int | None, str]


@dataclass(frozen=True)
class Reported:
    data: dict[str, Any]


@dataclass(frozen=True)
class Finished:
    """One test's whole protocol ended, reruns and teardown included."""


@dataclass(frozen=True)
class Broke:
    """The worker failed outside any test."""

    detail: str


Message = Started | Reported | Finished | Broke


@dataclass
class _Worker:
    name: str
    pid: int
    running: str = "no test yet"
    finished: int = 0
    heard_at: float = field(default_factory=time.monotonic)
    broke: list[str] = field(default_factory=list)


class _Reporter:
    """A worker's terminal reporter: every report goes to the parent, which prints it.

    Holds what plugins read off the real one: pytest-timeout its writer, for a hung
    test's stacks, and rerunfailures its stats.
    """

    def __init__(self, config: pytest.Config, parent: Connection) -> None:
        self.config = config
        self.parent = parent
        self.stats: dict[str, list[TestReport]] = {}
        self._tw = config.get_terminal_writer()

    def pytest_runtest_logstart(self, nodeid: str, location: tuple[str, int | None, str]) -> None:
        self.parent.send(Started(nodeid, location))

    def pytest_runtest_logreport(self, report: TestReport) -> None:
        data = self.config.hook.pytest_report_to_serializable(config=self.config, report=report)
        self.parent.send(Reported(data))


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--forks", type=int, default=0, help="run the tests in this many forked workers"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session: pytest.Session) -> bool | None:
    count = min(session.config.getoption("--forks"), len(session.items))
    # pytest's own loop reports a collection error, --collect-only and a run of one.
    if count < 2 or session.testsfailed or session.config.option.collectonly:
        return None
    _run(session, count)
    return True


def _run(session: pytest.Session, count: int) -> None:
    # Made before the fork, so every worker's own sits in this run's directory.
    _tmp_factory(session.config).getbasetemp()
    work, fill = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    # What is loaded stays loaded: no worker's collector walks it, or copies its pages.
    gc.collect()
    gc.freeze()
    workers: dict[Connection, _Worker] = {}
    for index in range(count):
        receive, send = Pipe(duplex=False)
        name = f"gw{index}"
        with warnings.catch_warnings():
            # The one other thread is rerunfailures' idle socket server, which no worker uses.
            warnings.filterwarnings(
                "ignore", "This process .* is multi-threaded", DeprecationWarning
            )
            pid = os.fork()
        if pid == 0:
            os.close(fill)
            for other in (receive, *workers):
                other.close()
            _work(session, name, count, work, send)
        send.close()
        workers[receive] = _Worker(name, pid)
    os.close(work)
    with os.fdopen(fill, "wb", buffering=0) as chunks:
        for first, length in _chunks(len(session.items), count):
            chunks.write(CHUNK.pack(first, length))
    _collect_reports(session, workers)


def _chunks(tests: int, workers: int) -> Iterator[tuple[int, int]]:
    """Cut the tests into chunks, in order: equal ones, then ever smaller ones."""
    most = tests // (workers * CHUNKS_PER_WORKER)
    first = 0
    while first < tests:
        left = (tests - first) // (workers * CHUNKS_PER_WORKER_LEFT)
        length = max(1, min(most, left))
        yield first, length
        first += length


def _collect_reports(session: pytest.Session, workers: dict[Connection, _Worker]) -> None:
    """Replay every worker's reports through this process's plugins until all workers end."""
    working = dict(workers)
    limit = _longest_limit(session) * SILENT_LIMITS
    while working:
        _abort_silent(working.values(), limit)
        for ready in wait(list(working), timeout=limit / 10 or None):
            connection = cast("Connection", ready)
            workers[connection].heard_at = time.monotonic()
            try:
                message = connection.recv()
            except EOFError:
                del working[connection]
            else:
                _replay(session, workers[connection], message)
    lost = [line for worker in workers.values() for line in _death(worker)]
    never_ran = len(session.items) - sum(worker.finished for worker in workers.values())
    if never_ran:
        lost.append(f"{never_ran} test(s) never ran")
    if lost:
        _fail(session, "\n".join(lost))
    if session.shouldfail:
        raise session.Failed(session.shouldfail)


def _longest_limit(session: pytest.Session) -> float:
    """Return the most seconds pytest-timeout gives one test, 0 when it gives none a limit."""
    limits = [float(session.config.getoption("--timeout", default=None) or 0)]
    for item in session.items:
        if (marker := item.get_closest_marker("timeout")) is not None:
            limits.append(float(marker.args[0] if marker.args else marker.kwargs.get("timeout", 0)))
    return max(limits)


def _abort_silent(workers: Iterable[_Worker], limit: float) -> None:
    """Abort each worker silent past limit: faulthandler prints where it hangs, _death names its test."""
    for worker in workers:
        if limit and time.monotonic() - worker.heard_at > limit:
            worker.broke.append(
                f"{worker.name} said nothing for {limit:.0f} s; its stacks are above"
            )
            os.kill(worker.pid, signal.SIGABRT)
            worker.heard_at = math.inf


def _replay(session: pytest.Session, worker: _Worker, message: Message) -> None:
    hook = session.config.hook
    match message:
        case Started(nodeid, location):
            worker.running = nodeid
            hook.pytest_runtest_logstart(nodeid=nodeid, location=location)
        case Reported(data):
            report = hook.pytest_report_from_serializable(config=session.config, data=data)
            hook.pytest_runtest_logreport(report=report)
        case Finished():
            worker.finished += 1
        case Broke(detail):
            worker.broke.append(detail)


def _death(worker: _Worker) -> list[str]:
    """Say how an ended worker died; nothing when it left cleanly."""
    _, status = os.waitpid(worker.pid, 0)
    if not status:
        return []
    code = os.waitstatus_to_exitcode(status)
    return [f"{worker.name} exited {code} running {worker.running}", *worker.broke]


def _fail(session: pytest.Session, detail: str) -> NoReturn:
    """Report the loss as a failed test, so the summary and the JUnit file name it, and stop."""
    where = "tests/_harness/forks.py"
    report = TestReport(f"{where}::workers", (where, None, where), {}, "failed", detail, "call")
    session.config.hook.pytest_runtest_logreport(report=report)
    raise session.Failed(detail)


def _work(
    session: pytest.Session, name: str, count: int, work: int, parent: Connection
) -> NoReturn:
    """Run chunks until none is left, then leave without the parent's shutdown."""
    code = 1
    try:
        _become_worker(session.config, name, count, parent)
        coverage = _own_coverage(session.config)
        indexes = _indexes(work)
        current = next(indexes, None)
        while current is not None:
            # Looked up before the test runs: its teardown keeps what the next one still uses.
            following = next(indexes, None)
            upcoming = None if following is None else session.items[following]
            item = session.items[current]
            item.config.hook.pytest_runtest_protocol(item=item, nextitem=upcoming)
            parent.send(Finished())
            current = following
        if coverage is not None:
            coverage.stop()
            coverage.save()
        code = 0
    except BaseException:  # the one place left to say why, before the process is gone
        parent.send(Broke(traceback.format_exc()))
    finally:
        parent.close()
        os._exit(code)


def _indexes(work: int) -> Iterator[int]:
    """Yield the tests of each chunk this worker takes; a read this small is never split."""
    while chunk := os.read(work, CHUNK.size):
        first, length = CHUNK.unpack(chunk)
        yield from range(first, first + length)


def _become_worker(config: pytest.Config, name: str, count: int, parent: Connection) -> None:
    os.environ["PYTEST_XDIST_WORKER"] = name
    os.environ["PYTEST_XDIST_WORKER_COUNT"] = str(count)
    # What xdist's worker_id fixture reads.
    vars(config)["workerinput"] = {"workerid": name}
    factory = _tmp_factory(config)
    own = factory.getbasetemp() / f"popen-{name}"
    own.mkdir()
    vars(factory)["_basetemp"] = own
    # The capture files came with the fork, so four workers would write into one another's.
    capture = config.pluginmanager.get_plugin("capturemanager")
    assert isinstance(capture, CaptureManager)
    capture.stop_global_capturing()
    capture.start_global_capturing()
    reporter = _Reporter(config, parent)
    config.pluginmanager.unregister(name="terminalreporter")
    config.pluginmanager.register(reporter, "terminalreporter")


def _tmp_factory(config: pytest.Config) -> TempPathFactory:
    factory = vars(config)["_tmp_path_factory"]
    assert isinstance(factory, TempPathFactory)
    return factory


def _own_coverage(config: pytest.Config) -> "Coverage | None":
    """Measure this worker in a session of its own, as coverage does after any fork.

    The inherited one is dropped the moment a test starts another. pytest-cov combines
    what each worker saves beside the parent's file.
    """
    plugin = config.pluginmanager.get_plugin("_cov")
    controller = getattr(plugin, "cov_controller", None)
    if controller is None:
        return None
    controller.cov.stop()
    controller.cov = type(controller.cov)(
        source=controller.cov_source,
        branch=controller.cov_branch,
        data_suffix=True,
        config_file=controller.cov_config,
    )
    controller.cov.start()
    return cast("Coverage", controller.cov)
