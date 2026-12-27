"""Run the executor's browser Python in the user's sandbox, through GAIA's runner there.

The runner (scripts/sandbox_browser/gaia_browser.py) holds browser-use's daemon and REPL
for one host session, attached through the host's gated CDP route. A cell is one
command whose stdout carries the questions the cell asks GAIA, one JSON line each; the
answers go back on its stdin, so the sandbox never needs a route to the API. A runner
that is not serving (the first cell, a recycled sandbox, an idle exit) is started and
the cell sent once more.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import json
from pathlib import Path
import re
import shlex
import time
from typing import cast

from e2b import AsyncSandbox, CommandExitException
from e2b.sandbox_async.commands.command_handle import AsyncCommandHandle
from pydantic import BaseModel, Field, TypeAdapter

from app.browser_host import sandbox_wire
from app.browser_host.sandbox_wire import (
    Answer,
    Asked,
    CellRequest,
    Page,
    RefusalNote,
    RunnerOutput,
)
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
    SANDBOX_BROWSER_START_TIMEOUT_SECONDS,
)
from app.services.browser.exceptions import BrowserUnavailableError
from app.services.browser.session import BrowserHostSession
from app.services.sandbox import CodingSandbox, acquire_sandbox
from app.services.sandbox.hidden_memories import without_memories
from app.services.sandbox.local_sandbox import LocalDockerSandbox
from shared.py.wide_events import log

_RUNNER_SOURCE = Path(__file__).resolve().parents[3] / "scripts" / "sandbox_browser"
#: Every file the runner directory holds: the runner, its REPL helpers and the wire they share.
RUNNER_SOURCES = (
    *(_RUNNER_SOURCE / name for name in SANDBOX_BROWSER_RUNNER_FILES),
    Path(sandbox_wire.__file__),
)
_LOG_TAIL_LINES = 20
_STDERR_TAIL_CHARS = 2000


_OUTPUT: TypeAdapter[RunnerOutput] = TypeAdapter(RunnerOutput)

#: Answers a cell's question; the answer goes back to the cell as one JSON line.
Answerer = Callable[[Asked], Awaitable[Answer]]


class CellImage(BaseModel):
    """An image the cell showed, as browser-use's screenshot helpers report it."""

    data: str
    media_type: str


class CellResult(BaseModel):
    """What one cell did, as browser-use's REPL reported it, plus the page it left."""

    output: str = ""
    error: str | None = None
    #: Images the cell showed (browser-use's screenshot helpers).
    images: list[CellImage] = Field(default_factory=list)
    page: Page
    refusal: RefusalNote | None = None


class _Lines:
    """Split a command's stdout chunks into JSON lines, queued in order."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, object]] = asyncio.Queue()
        self._partial = ""

    def feed(self, chunk: str) -> None:
        *lines, self._partial = (self._partial + chunk).split("\n")
        for line in lines:
            if line.strip():
                self.queue.put_nowait(json.loads(line))


def _runners_of(conversation_id: str) -> str:
    """Return the pkill pattern for a conversation's runners, anchored so the shell running pkill never matches."""
    command = f"{SANDBOX_BROWSER_PYTHON} {SANDBOX_BROWSER_RUNNER} serve {conversation_id} "
    return "^" + re.sub(r"([.^$*+?()\[\]{}|\\])", r"\\\1", command)


async def _install(sbx: AsyncSandbox) -> None:
    """Write the API's runner files and install the pinned browser-use unless the sandbox has it."""
    for source in RUNNER_SOURCES:
        await sbx.files.write(str(SANDBOX_BROWSER_RUNNER_DIR / source.name), source.read_text())
    await sbx.commands.run(
        SANDBOX_BROWSER_INSTALL_COMMAND, timeout=SANDBOX_BROWSER_INSTALL_TIMEOUT_SECONDS
    )


async def _start_runner(
    sbx: AsyncSandbox, conversation_id: str, host: BrowserHostSession, *, hide_memories: bool
) -> None:
    """End the conversation's older runners and start one for host's session.

    Every cell runs inside the runner, so hiding the memory folders from it hides them from all.
    """
    log_file = SANDBOX_BROWSER_LOG_DIR / f"{host.session_id}.log"
    await sbx.commands.run(f"mkdir -p {SANDBOX_BROWSER_LOG_DIR}")
    # As root: a runner started with the folders hidden is invisible to the sandbox user.
    await sbx.commands.run(
        f"pkill -f {shlex.quote(_runners_of(conversation_id))} || true", user="root"
    )
    lines = _Lines()
    serve = " ".join(
        [
            str(SANDBOX_BROWSER_PYTHON),
            str(SANDBOX_BROWSER_RUNNER),
            "serve",
            shlex.quote(conversation_id),
            shlex.quote(host.session_id),
            f"--idle-seconds {BROWSER_RUNNER_IDLE_SECONDS}",
            f"2>>{log_file}",
        ]
    )
    script, user = without_memories(sbx, serve) if hide_memories else (serve, None)
    handle = await sbx.commands.run(
        script,
        user=user,
        background=True,
        envs={"BU_CDP_WS": host.cdp_url, **SANDBOX_BROWSER_QUIET_ENV},
        on_stdout=lines.feed,
        timeout=0,
    )
    exited = asyncio.ensure_future(_stderr_at_exit(handle))
    try:
        async with asyncio.timeout(SANDBOX_BROWSER_START_TIMEOUT_SECONDS):
            while "ready" not in await _next_line(lines, exited):
                pass
    except (TimeoutError, BrowserUnavailableError) as exc:
        await handle.kill()
        tail = await sbx.commands.run(f"tail -n {_LOG_TAIL_LINES} {log_file} || true")
        raise BrowserUnavailableError(
            f"The browser runner did not start in the sandbox: {tail.stdout.strip()}"
        ) from exc
    finally:
        exited.cancel()
    await handle.disconnect()


async def _send(handle: AsyncCommandHandle, message: Mapping[str, object]) -> None:
    await handle.send_stdin(json.dumps(message) + "\n")


async def _stderr_at_exit(handle: AsyncCommandHandle) -> str:
    """Wait for the command to exit; return what it wrote to stderr."""
    try:
        return (await handle.wait()).stderr
    except CommandExitException as exc:
        return exc.stderr


async def _next_line(lines: _Lines, exited: asyncio.Task[str]) -> RunnerOutput:
    """Return the command's next line, validated; raise once it exits without one."""
    get = asyncio.ensure_future(lines.queue.get())
    try:
        await asyncio.wait({get, exited}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        get.cancel()
    if get.done() and not get.cancelled():
        return _OUTPUT.validate_python(get.result())
    # Every stdout callback runs before the exit is reported, so a last line is queued by now.
    if not lines.queue.empty():
        return _OUTPUT.validate_python(lines.queue.get_nowait())
    raise BrowserUnavailableError(
        f"The browser runner ended the cell without an answer: {exited.result()[-_STDERR_TAIL_CHARS:]}"
    )


async def _cell(sbx: AsyncSandbox, session_id: str, code: str, answer: Answerer) -> RunnerOutput:
    """Run one cell through the session's runner; return its last line, a result or down."""
    lines = _Lines()
    handle = await sbx.commands.run(
        f"{SANDBOX_BROWSER_PYTHON} {SANDBOX_BROWSER_RUNNER} cell {shlex.quote(session_id)}",
        background=True,
        stdin=True,
        envs=SANDBOX_BROWSER_QUIET_ENV,
        on_stdout=lines.feed,
        timeout=BROWSER_CELL_TIMEOUT_SECONDS + BROWSER_CELL_COMMAND_MARGIN_SECONDS,
    )
    exited = asyncio.ensure_future(_stderr_at_exit(handle))
    await _send(handle, CellRequest(code=code, timeout=BROWSER_CELL_TIMEOUT_SECONDS))
    deadline = BROWSER_CELL_TIMEOUT_SECONDS + BROWSER_CELL_COMMAND_MARGIN_SECONDS
    try:
        async with asyncio.timeout(deadline):
            line: RunnerOutput = await _next_line(lines, exited)
            while "ask" in line:
                await _send(handle, await answer(cast(Asked, line["ask"])))
                line = await _next_line(lines, exited)
    except TimeoutError as exc:
        raise BrowserUnavailableError(
            f"The browser runner did not answer the cell within {deadline:g}s"
        ) from exc
    finally:
        exited.cancel()
        await handle.kill()
    return line


def navigation_cell(url: str) -> str:
    """Return the cell that opens url and waits for it to load."""
    return f"goto_url({json.dumps(url)})\n_ = wait_for_load()"


async def prepare_sandbox(user_id: str) -> None:
    """Wake the user's sandbox and install the runner, while the host opens the browser."""
    async with acquire_sandbox(user_id) as sbx:
        await _install(_e2b(sbx))


async def start_cell_runner(
    user_id: str, conversation_id: str, host: BrowserHostSession, *, hide_memories: bool = False
) -> None:
    """Start the conversation's runner on host's session, so its first cell finds it serving."""
    async with acquire_sandbox(user_id) as sbx:
        await _start_runner(_e2b(sbx), conversation_id, host, hide_memories=hide_memories)


async def run_cell(
    user_id: str,
    conversation_id: str,
    host: BrowserHostSession,
    code: str,
    answer: Answerer,
    *,
    hide_memories: bool = False,
) -> CellResult:
    """Run code as one browser-use cell on host's session, answering its questions through answer."""
    started = time.monotonic()
    async with acquire_sandbox(user_id) as sbx:
        sandbox = _e2b(sbx)
        line: RunnerOutput = await _cell(sandbox, host.session_id, code, answer)
        restarted = "down" in line
        if restarted:
            await _install(sandbox)
            await _start_runner(sandbox, conversation_id, host, hide_memories=hide_memories)
            line = await _cell(sandbox, host.session_id, code, answer)
        if "result" not in line:
            raise BrowserUnavailableError("The browser runner in the sandbox did not answer.")
        result = CellResult.model_validate(line["result"])
    refusal: RefusalNote | None = result.refusal
    page: Page = result.page
    log.set_ns(
        "browser",
        cell={
            "ms": round((time.monotonic() - started) * 1000),
            "runner_started": restarted,
            "errored": bool(result.error),
            "refusal": refusal["kind"] if refusal else None,
            "page_unread": bool(page["unread"]),
        },
    )
    return result


def _e2b(sbx: CodingSandbox) -> AsyncSandbox:
    """Refuse the local Docker sandbox, which runs no background command a cell needs."""
    if isinstance(sbx, LocalDockerSandbox):
        raise BrowserUnavailableError("The browser runs only beside the cloud sandbox.")
    return sbx
