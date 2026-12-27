"""Running browser cells through GAIA's runner in the user's sandbox, against a scripted fake sandbox."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
import json
import re
import shlex
from types import SimpleNamespace
from typing import Any, cast

from e2b import CommandExitException
from e2b.sandbox_async.commands.command_handle import AsyncCommandHandle
from pydantic import ValidationError
import pytest

from app.browser_host.sandbox_wire import Answer, Asked, CheckQuestion, Question
from app.constants.browser import BROWSER_RUNNER_IDLE_SECONDS
from app.constants.browser_sandbox import (
    BROWSER_CELL_COMMAND_MARGIN_SECONDS,
    BROWSER_CELL_TIMEOUT_SECONDS,
    SANDBOX_BROWSER_INSTALL_COMMAND,
    SANDBOX_BROWSER_INSTALL_TIMEOUT_SECONDS,
    SANDBOX_BROWSER_LOG_DIR,
    SANDBOX_BROWSER_PYTHON,
    SANDBOX_BROWSER_QUIET_ENV,
    SANDBOX_BROWSER_RUNNER,
    SANDBOX_BROWSER_RUNNER_DIR,
    SANDBOX_BROWSER_RUNNER_FILES,
)
from app.services.browser import host_client, sandbox_runner
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.host_client import HostAddress
from app.services.browser.sandbox_runner import (
    RUNNER_SOURCES,
    prepare_sandbox,
    run_cell,
)
from app.services.sandbox.local_sandbox import LocalDockerSandbox
from tests.helpers import captured_wide_event
from tests.unit.services.browser.conftest import host_session

pytestmark = pytest.mark.unit

_TAB = {"id": "t", "url": "u", "title": "T"}
_RESULT = {"result": {"output": "42", "page": {"attached": _TAB, "tabs": [_TAB], "unread": None}}}


def _line(payload: dict[str, Any]) -> str:
    return json.dumps(payload) + "\n"


#: What a cell does when it reads a stdin line: print a chunk, "EXIT", or act on its handle.
_Step = str | Callable[["_Handle"], object]


class _Handle:
    """One background command: answers its stdin from a script, exits when told."""

    def __init__(
        self, on_stdout: Callable[[str], None] | None, script: list[_Step], *, stderr: str = ""
    ) -> None:
        self._out = on_stdout or (lambda _chunk: None)
        self._script = script
        self._stderr = stderr
        self.stdin: list[dict[str, Any]] = []
        self.killed = False
        self.disconnected = False
        self.exited: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    def say(self, chunk: str) -> None:
        self._out(chunk)

    def exit(self) -> None:
        if not self.exited.done():
            self.exited.set_result(None)

    async def wait(self) -> SimpleNamespace:
        await self.exited
        raise CommandExitException(stdout="", stderr=self._stderr, exit_code=1, error=None)

    async def send_stdin(self, data: str) -> None:
        self.stdin.append(json.loads(data))
        step = self._script.pop(0) if self._script else ""
        if not isinstance(step, str):
            step(self)
        elif step == "EXIT":
            self.exit()
        elif step:
            self.say(step)

    async def kill(self) -> bool:
        self.killed = True
        self.exit()
        return True

    async def disconnect(self) -> None:
        self.disconnected = True


class _Sandbox:
    """The e2b surface the runner uses: files.write and commands.run."""

    def __init__(
        self,
        cells: list[list[_Step]],
        *,
        ready: bool = True,
        serve_dies: bool = False,
        stderr: str = "",
    ) -> None:
        self.cells = cells
        self.ready = ready
        self.serve_dies = serve_dies
        self.stderr = stderr
        self.written: dict[str, str] = {}
        self.foreground: list[str] = []
        self.foreground_timeouts: dict[str, float | None] = {}
        self.handles: list[tuple[str, dict[str, Any], _Handle]] = []
        self.files = SimpleNamespace(write=self._write)
        self.commands = SimpleNamespace(run=self._run)

    async def _write(self, path: str, data: str) -> None:
        self.written[path] = data

    async def _run(self, cmd: str, **kw: Any) -> SimpleNamespace | _Handle:
        if not kw.get("background"):
            self.foreground.append(cmd)
            self.foreground_timeouts[cmd] = kw.get("timeout")
            log = SANDBOX_BROWSER_LOG_DIR / "s1.log"
            tail = cmd == f"tail -n {sandbox_runner._LOG_TAIL_LINES} {log} || true"
            return SimpleNamespace(stdout="runner log tail\n" if tail else "")
        if " serve " in cmd:
            handle = _Handle(kw.get("on_stdout"), [])
            if self.ready:
                handle.say(_line({"ready": True}))
            if self.serve_dies:
                handle.exit()
        else:
            handle = _Handle(kw.get("on_stdout"), self.cells.pop(0), stderr=self.stderr)
        self.handles.append((cmd, kw, handle))
        return handle


@pytest.fixture
def sandbox(monkeypatch: pytest.MonkeyPatch) -> Callable[..., _Sandbox]:
    def _install(cells: list[list[_Step]], **kw: Any) -> _Sandbox:
        fake = _Sandbox(cells, **kw)

        @asynccontextmanager
        async def _acquire(user_id: str) -> AsyncGenerator[_Sandbox]:
            assert user_id == "u1"
            yield fake

        monkeypatch.setattr(sandbox_runner, "acquire_sandbox", _acquire)
        return fake

    return _install


@pytest.fixture(autouse=True)
def cell_notes(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, float]]:
    """Record what the browser host is told of running cells: each session and its seconds."""
    notes: list[tuple[str, float]] = []

    async def _note(host: HostAddress, seconds: float) -> None:
        notes.append((host.session_id, seconds))

    monkeypatch.setattr(host_client, "note_cell", _note)
    return notes


async def _no_questions(question: Asked) -> Answer:
    raise AssertionError(f"the cell asked {question}")


async def test_a_cell_runs_on_the_serving_runner_and_its_result_comes_back(sandbox: Any) -> None:
    fake = sandbox([[_line(_RESULT)]])

    result = await run_cell("u1", "c1", host_session(), "print(42)", _no_questions)

    assert result.output == "42"
    assert result.page["attached"] == _TAB
    cmd, kw, handle = fake.handles[0]
    assert cmd.endswith("gaia_browser.py cell s1")
    assert kw["stdin"] is True
    assert kw["envs"] == SANDBOX_BROWSER_QUIET_ENV
    assert kw["timeout"] == BROWSER_CELL_TIMEOUT_SECONDS + BROWSER_CELL_COMMAND_MARGIN_SECONDS
    assert handle.stdin == [{"code": "print(42)", "timeout": BROWSER_CELL_TIMEOUT_SECONDS}]
    assert handle.killed
    assert fake.written == {}


async def test_a_cell_s_questions_are_answered_on_its_stdin(sandbox: Any) -> None:
    ask = _line({"ask": {"type": "check", "refusal_id": "r1"}})
    fake = sandbox([[ask, _line(_RESULT)]])
    asked: list[Asked] = []

    async def answer(question: Asked) -> Answer:
        asked.append(question)
        return {"permitted": True}

    await run_cell("u1", "c1", host_session(), "js('x')", answer)

    assert asked == [CheckQuestion(type=Question.CHECK, refusal_id="r1")]
    assert fake.handles[0][2].stdin[1] == {"permitted": True}


@pytest.mark.parametrize(
    "question",
    [
        {"type": "read_secret", "name": "pw"},
        {"type": "check"},
        {"type": "type_secret"},
        {"type": "refused", "refusal_id": "r1"},
    ],
    ids=["unknown", "check-without-refusal", "secret-without-name", "refused-is-the-runners-own"],
)
async def test_a_question_the_api_cannot_answer_fails_the_cell(
    sandbox: Any, question: dict[str, str]
) -> None:
    sandbox([[_line({"ask": question})]])

    with pytest.raises(ValidationError):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)


async def test_a_line_split_across_chunks_is_read_whole(sandbox: Any) -> None:
    text = _line(_RESULT)
    sandbox([[lambda cell: (cell.say(text[:10]), cell.say(text[10:]))]])

    result = await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert result.output == "42"


async def test_a_runner_that_is_not_serving_is_installed_started_and_the_cell_sent_again(
    sandbox: Any,
) -> None:
    ask = _line({"ask": {"type": "check", "refusal_id": "r1"}})
    fake = sandbox([[_line({"down": True})], [ask, _line(_RESULT)]])
    asked: list[Asked] = []

    async def answer(question: Asked) -> Answer:
        asked.append(question)
        return {"permitted": True}

    result = await run_cell("u1", "c1", host_session(), "1", answer)

    assert result.output == "42"
    assert asked == [CheckQuestion(type=Question.CHECK, refusal_id="r1")]
    assert fake.written == {
        str(SANDBOX_BROWSER_RUNNER_DIR / path.name): path.read_text() for path in RUNNER_SOURCES
    }
    assert fake.foreground_timeouts[SANDBOX_BROWSER_INSTALL_COMMAND] == (
        SANDBOX_BROWSER_INSTALL_TIMEOUT_SECONDS
    )
    serve_cmd, serve_kw, serve = next(handle for handle in fake.handles if " serve " in handle[0])
    assert shlex.split(serve_cmd) == [
        str(SANDBOX_BROWSER_PYTHON),
        str(SANDBOX_BROWSER_RUNNER),
        "serve",
        "c1",
        "s1",
        "--idle-seconds",
        str(BROWSER_RUNNER_IDLE_SECONDS),
        f"2>>{SANDBOX_BROWSER_LOG_DIR / 's1.log'}",
    ]
    # e2b stops a command at its timeout; 0 lets the runner outlive this call.
    assert serve_kw["timeout"] == 0
    assert serve_kw["envs"]["BU_CDP_WS"] == "ws://host/cdp/s1"
    assert serve.disconnected
    assert not serve.killed
    cells = [(cmd, handle.stdin[0]["code"]) for cmd, _, handle in fake.handles if " cell " in cmd]
    assert [(cmd.split()[-1], code) for cmd, code in cells] == [("s1", "1"), ("s1", "1")]


async def test_a_runner_started_ahead_serves_the_first_cell_without_a_restart(
    sandbox: Any,
) -> None:
    fake = sandbox([[_line(_RESULT)]])

    await sandbox_runner.start_cell_runner("u1", "c1", host_session())
    result = await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert result.output == "42"
    [serve_cmd] = [cmd for cmd, _, _ in fake.handles if " serve " in cmd]
    assert " serve c1 s1 " in serve_cmd
    assert SANDBOX_BROWSER_INSTALL_COMMAND not in fake.foreground


async def test_the_runner_cleanup_matches_runners_but_not_its_own_shell(sandbox: Any) -> None:
    fake = sandbox([[_line({"down": True})], [_line(_RESULT)]])

    await run_cell("u1", "c1", host_session(), "1", _no_questions)

    cleanup = next(cmd for cmd in fake.foreground if "pkill" in cmd)
    words = shlex.split(cleanup)
    pattern = words[words.index("-f") + 1]
    runner = f"{SANDBOX_BROWSER_PYTHON} {SANDBOX_BROWSER_RUNNER} serve c1 s0 --idle-seconds 9"
    assert re.search(pattern, runner)
    assert not re.search(pattern, runner.replace("serve c1 ", "serve c10 "))
    assert not re.search(pattern, runner.replace(".py ", "_py "))
    assert not re.search(pattern, f"/bin/bash -l -c {cleanup}")


async def test_a_runner_that_never_becomes_ready_fails_with_its_log(
    sandbox: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_runner, "SANDBOX_BROWSER_START_TIMEOUT_SECONDS", 0.01)
    fake = sandbox([[_line({"down": True})]], ready=False)

    with pytest.raises(
        BrowserUnavailableError, match="did not start in the sandbox: runner log tail"
    ):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert next(handle for cmd, _, handle in fake.handles if " serve " in cmd).killed


async def test_a_runner_that_dies_while_starting_fails_at_once_with_its_log(sandbox: Any) -> None:
    sandbox([[_line({"down": True})]], ready=False, serve_dies=True)

    async with asyncio.timeout(1):
        with pytest.raises(
            BrowserUnavailableError, match="did not start in the sandbox: runner log tail"
        ):
            await run_cell("u1", "c1", host_session(), "1", _no_questions)


async def test_a_cell_whose_command_exits_without_an_answer_fails_at_once_with_its_stderr(
    sandbox: Any,
) -> None:
    fake = sandbox([["EXIT"]], stderr="Traceback ... no close frame")

    with pytest.raises(BrowserUnavailableError) as failed:
        await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert str(failed.value) == (
        "The browser runner ended the cell without an answer: Traceback ... no close frame"
    )
    assert fake.handles[0][2].killed


async def test_a_last_line_written_as_the_cell_exits_is_still_read(sandbox: Any) -> None:
    sandbox([[lambda cell: (cell.exit(), cell.say(_line(_RESULT)))]])

    result = await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert result.output == "42"


async def test_a_line_that_lands_in_the_same_turn_as_the_exit_is_read_not_lost() -> None:
    lines = sandbox_runner._Lines()
    exited: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def last_words() -> None:
        await asyncio.sleep(0)
        exited.set_result("")
        # The line lands after the exit wakes _next_line but before it reads the queue.
        await asyncio.sleep(0)
        lines.feed(_line({"down": True}))

    speaker = asyncio.ensure_future(last_words())

    line = await sandbox_runner._next_line(lines, cast(asyncio.Task[str], exited))

    assert line == {"down": True}
    await speaker


def test_a_navigation_cell_opens_the_url_as_a_python_string_whatever_it_holds() -> None:
    assert sandbox_runner.navigation_cell('https://a.test/?q="x"') == (
        'goto_url("https://a.test/?q=\\"x\\"")\n_ = wait_for_load()'
    )


async def test_a_cell_the_gate_stopped_logs_the_stops_kind(sandbox: Any) -> None:
    refusal = {"refusal_id": "r1", "kind": "needs_approval", "summary": "Pay"}
    sandbox([[_line({"result": {**_RESULT["result"], "refusal": refusal}})]])

    async with captured_wide_event() as event:
        await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert event["browser"]["cell"]["refusal"] == "needs_approval"


async def test_a_runner_still_down_after_its_restart_is_unavailable(sandbox: Any) -> None:
    sandbox([[_line({"down": True})], [_line({"down": True})]])

    with pytest.raises(
        BrowserUnavailableError, match=r"^The browser runner in the sandbox did not answer\.$"
    ):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)


async def test_a_line_the_runner_never_prints_fails_the_cell(sandbox: Any) -> None:
    sandbox([[_line({"something": "else"})]])

    with pytest.raises(ValidationError):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)


async def test_a_successful_exit_reads_its_stderr_too() -> None:
    handle = SimpleNamespace(wait=lambda: _done(SimpleNamespace(stderr="warn")))

    assert await sandbox_runner._stderr_at_exit(cast(AsyncCommandHandle, handle)) == "warn"


async def _done(value: object) -> object:
    return value


async def test_preparing_the_sandbox_installs_the_runner(sandbox: Any) -> None:
    fake = sandbox([])

    await prepare_sandbox("u1")

    assert sorted(fake.written) == sorted(
        str(SANDBOX_BROWSER_RUNNER_DIR / name)
        for name in (*SANDBOX_BROWSER_RUNNER_FILES, "sandbox_wire.py")
    )
    assert fake.foreground == [SANDBOX_BROWSER_INSTALL_COMMAND]


async def test_the_local_docker_sandbox_cannot_run_the_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = LocalDockerSandbox.__new__(LocalDockerSandbox)

    @asynccontextmanager
    async def _acquire(_user_id: str) -> AsyncGenerator[LocalDockerSandbox]:
        yield local

    monkeypatch.setattr(sandbox_runner, "acquire_sandbox", _acquire)

    with pytest.raises(
        BrowserUnavailableError, match=r"^The browser runs only beside the cloud sandbox\.$"
    ):
        await prepare_sandbox("u1")


async def test_a_prompt_cell_is_answered_within_the_cell_budget_plus_its_margin(
    sandbox: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_runner, "BROWSER_CELL_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(sandbox_runner, "BROWSER_CELL_COMMAND_MARGIN_SECONDS", 5)
    sandbox([[_line(_RESULT)]])

    result = await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert result.output == "42"


async def test_a_cell_that_never_answers_is_ended_at_its_budget(
    sandbox: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_runner, "BROWSER_CELL_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(sandbox_runner, "BROWSER_CELL_COMMAND_MARGIN_SECONDS", 0.01)
    fake = sandbox([[]])

    with pytest.raises(BrowserUnavailableError, match="did not answer"):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert fake.handles[0][2].killed


_CELL_SECONDS = BROWSER_CELL_TIMEOUT_SECONDS + BROWSER_CELL_COMMAND_MARGIN_SECONDS


async def test_the_page_is_kept_awake_for_the_cell_and_let_go_after_it(
    sandbox: Callable[..., _Sandbox], cell_notes: list[tuple[str, float]]
) -> None:
    during: list[tuple[str, float]] = []

    def _answer(handle: _Handle) -> None:
        during.extend(cell_notes)
        handle.say(_line(_RESULT))

    sandbox([[_answer]])

    await run_cell("u1", "c1", host_session(), "sleep(5)", _no_questions)

    assert during == [("s1", _CELL_SECONDS)]
    assert cell_notes == [("s1", _CELL_SECONDS), ("s1", 0)]


async def test_a_cell_that_fails_still_lets_the_page_go(
    sandbox: Callable[..., _Sandbox], cell_notes: list[tuple[str, float]]
) -> None:
    sandbox([["EXIT"]])

    with pytest.raises(BrowserUnavailableError):
        await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert cell_notes[-1] == ("s1", 0)


async def test_a_cells_result_stands_when_the_host_cannot_be_told_it_ended(
    sandbox: Callable[..., _Sandbox], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _unreachable_at_the_end(_host: HostAddress, seconds: float) -> None:
        if seconds == 0:
            raise BrowserUnavailableError("gone")

    monkeypatch.setattr(host_client, "note_cell", _unreachable_at_the_end)
    sandbox([[_line(_RESULT)]])

    async with captured_wide_event() as event:
        result = await run_cell("u1", "c1", host_session(), "1", _no_questions)

    assert result.output == "42"
    assert event["warnings"][0]["error_type"] == "BrowserUnavailableError"
