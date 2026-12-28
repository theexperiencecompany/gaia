"""GAIA's browser runner in the user's sandbox: browser-use's own Browser and Repl, kept between cells.

serve CONVERSATION SESSION: started by the API when the browser opens, with BU_CDP_WS (the
host's gated CDP URL for that host session). It holds the browser-harness daemon and the
REPL worker, listens on the session's unix socket, and exits once the host session is
gone (its CDP connection answers no command) or no cell came for --idle-seconds.

cell SESSION: one browser_python call. Reads {"code", "timeout"} from stdin and runs it
through serve, a worker's start counted inside the timeout and the tab read after it
bounded on its own. A question the cell asks GAIA (a page-JavaScript check, a secret to type)
is printed as one {"ask": ...} line, and its answer is read back from stdin. The last
line printed is {"result": ...}, or {"down": true} when no runner serves the session.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
from typing import cast

from browser_use import Browser
from browser_use.browser.browser import _daemon_cdp, _daemon_request
from browser_use.repl.session import Repl
from sandbox_wire import (
    Answer,
    AnswerError,
    AskLine,
    AskOp,
    CellOp,
    CellRequest,
    CheckQuestion,
    DownLine,
    Page,
    Question,
    ReadyLine,
    RefusalNote,
    RefusedQuestion,
    ResultLine,
    RunnerOp,
    Tab,
    TypeSecretQuestion,
)

#: Where serve listens, one socket per host session; the worker reaches it through
#: BU_GAIA_SOCKET (a BU_ name crosses its env allowlist).
SOCKET_DIR = Path("/tmp/gaia-browser")  # nosec B108 -- the sandbox's own tmp, one user
WORKSPACE = Path.home() / ".gaia-browser"
HELPERS_FILE = Path(__file__).with_name("agent_helpers.py")
#: Binds GAIA's names in a fresh worker: it defines its own type_secret after the helpers load.
_SETUP_CELL = (
    "type_secret = gaia_type_secret\ndel secret_names\n"
    "_gaia_after_cell = gaia_after_cell\ndel gaia_after_cell"
)
#: Prints what the cell did to the page.
_AFTER_CELL = "_gaia_after_cell()"
#: Judges what the cell's last press sent.
_SETTLE_SENDS = "gaia_settle_sends(wait=True)"
_SETTLE_SENDS_SECONDS = 30.0
#: How long listing the page after a cell may take.
_AFTER_CELL_SECONDS = 8.0
_STREAM_LIMIT = 64 * 1024 * 1024
_IDLE_CHECK_SECONDS = 15.0
#: How long the tab read after a cell may take; the API's cell margin covers it.
_PAGE_READ_SECONDS = 5.0
#: What a cell's code still gets when its worker's start took nearly all of its timeout.
_MIN_CELL_SECONDS = 1.0


class _Runner:
    """One browser and its REPL; one cell at a time, its questions relayed to the cell's client."""

    def __init__(self, browser: Browser, repl: Repl) -> None:
        self.browser = browser
        self.repl = repl
        self.worker_pid: int | None = None
        self.client: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        self.refusal: RefusalNote | None = None
        self.last_used = time.monotonic()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request = cast("CellOp | AskOp", json.loads(await reader.readline()))
            if request["op"] == RunnerOp.CELL:
                await self._cell(request, reader, writer)
            else:
                writer.write(json.dumps(await self._answer(request["ask"])).encode() + b"\n")
        finally:
            with contextlib.suppress(ConnectionError):
                await writer.drain()
            writer.close()

    async def _answer(
        self, question: CheckQuestion | TypeSecretQuestion | RefusedQuestion
    ) -> Answer | None:
        """Answer a cell's question through its client; a refused step is kept here and needs no answer."""
        if question["type"] == Question.REFUSED:
            self.refusal = question["refusal"]
            return None
        if self.client is None:
            return AnswerError(error="no cell is running")
        reader, writer = self.client
        writer.write(json.dumps(AskLine(ask=question)).encode() + b"\n")
        await writer.drain()
        return cast("Answer", json.loads(await reader.readline()))

    async def _cell(
        self, request: CellOp, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.client, self.refusal = (reader, writer), None
        self.last_used = time.monotonic()
        try:
            result = await self._run(request["code"], self.last_used + request["timeout"])
            await self._settle_sends(result)
        finally:
            self.client = None
            self.last_used = time.monotonic()
        try:
            async with asyncio.timeout(_PAGE_READ_SECONDS):
                result["page"] = await asyncio.to_thread(self._page)
        except (RuntimeError, OSError) as exc:
            # The cell already ran (and may have acted): its result must reach GAIA regardless.
            result["page"] = Page(attached=None, tabs=[], unread=repr(exc))
        await self._list_page(result)
        # What the page sent while it was read.
        await self._settle_sends(result)
        result["refusal"] = self.refusal
        writer.write(json.dumps(ResultLine(result=result)).encode() + b"\n")

    async def _run(self, code: str, deadline: float) -> dict[str, object]:
        """Run code in a set-up worker, the worker's start and setup counted against the cell's own deadline."""
        try:
            async with asyncio.timeout(deadline - time.monotonic()):
                await self._set_up_worker()
        except TimeoutError:
            return {"error": "The browser worker did not start in time; run the cell again"}
        return cast(
            "dict[str, object]",
            await self.repl.call("exec", code, max(deadline - time.monotonic(), _MIN_CELL_SECONDS)),
        )

    async def _settle_sends(self, result: dict[str, object]) -> None:
        """Have GAIA judge what the cell's last press still sends, unless the cell already ended at a stop."""
        if self.refusal is not None or self.repl.proc is None:
            return
        settled = await self.repl.call("exec", _SETTLE_SENDS, _SETTLE_SENDS_SECONDS)
        if settled.get("error") and not result.get("error"):
            result["error"] = settled["error"]

    async def _list_page(self, result: dict[str, object]) -> None:
        """Add to a cell's output what it did to the page, unless its worker is gone."""
        if self.repl.proc is None or self.repl.proc.pid != self.worker_pid:
            return
        listed = await self.repl.call("exec", _AFTER_CELL, _AFTER_CELL_SECONDS)
        said = listed.get("output") or (
            f"[page] not listed: {listed['error']}" if listed.get("error") else ""
        )
        result["output"] = "\n".join(filter(None, [cast("str", result.get("output")), said]))

    async def _set_up_worker(self) -> None:
        """Rebind type_secret in a worker started since the last cell (the first, or one a timeout replaced)."""
        pid = self.repl.proc.pid if self.repl.proc is not None else None
        if pid is not None and pid == self.worker_pid:
            return
        await self.repl.call("exec", _SETUP_CELL, 30)
        self.worker_pid = self.repl.proc.pid if self.repl.proc is not None else None

    def _page(self) -> Page:
        """The attached tab and every page tab, read after the cell."""
        name = self.browser.name
        current = _daemon_request(name, {"meta": "current_tab"}).get("targetId")
        targets = _daemon_cdp(name, "Target.getTargets")["targetInfos"]
        tabs = [
            Tab(id=t["targetId"], url=t["url"], title=t["title"])
            for t in targets
            if t["type"] == "page"
        ]
        attached = next((tab for tab in tabs if tab["id"] == current), None)
        return Page(attached=attached, tabs=tabs, unread=None)


def _socket(session: str) -> Path:
    return SOCKET_DIR / f"{session}.sock"


def _host_gone(runner: _Runner) -> bool:
    """Whether the host ended the session: its CDP connection then fails every live command."""
    try:
        _daemon_cdp(runner.browser.name, "Target.getTargets")
    except (RuntimeError, OSError):
        return True
    return False


async def _exit_when_done(runner: _Runner, idle_seconds: float) -> None:
    """Return between cells once the host session is gone or no cell has run for idle_seconds."""
    while True:
        await asyncio.sleep(_IDLE_CHECK_SECONDS)
        if runner.client is not None:
            continue
        idle_for = time.monotonic() - runner.last_used
        if idle_for >= idle_seconds or await asyncio.to_thread(_host_gone, runner):
            return


async def serve(session: str, idle_seconds: float) -> None:
    os.environ["BU_NAME"] = session
    browser = Browser(cdp_url=os.environ["BU_CDP_WS"])
    env = await browser.start()
    socket_path = _socket(session)
    env["BU_GAIA_SOCKET"] = str(socket_path)
    # The helpers the worker loads read the shared wire from here.
    env["PYTHONPATH"] = str(Path(__file__).parent)
    workspace = WORKSPACE / session
    agent_workspace = workspace / ".browser-use" / "agent-workspace"
    agent_workspace.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(HELPERS_FILE, agent_workspace / "agent_helpers.py")
    repl = Repl(workspace, env, reattach=browser.reattach)
    runner = _Runner(browser, repl)
    SOCKET_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    socket_path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(runner.handle, socket_path, limit=_STREAM_LIMIT)
    print(json.dumps(ReadyLine(ready=True)), flush=True)
    try:
        async with server:
            await _exit_when_done(runner, idle_seconds)
    finally:
        socket_path.unlink(missing_ok=True)
        await repl.close()
        await browser.stop()


async def cell(session: str) -> None:
    request = cast("CellRequest", json.loads(sys.stdin.readline()))
    try:
        reader, writer = await asyncio.open_unix_connection(_socket(session), limit=_STREAM_LIMIT)
    except (FileNotFoundError, ConnectionRefusedError):
        print(json.dumps(DownLine(down=True)), flush=True)
        return
    writer.write(json.dumps(CellOp(op=RunnerOp.CELL, **request)).encode() + b"\n")
    await writer.drain()
    while line := await reader.readline():
        sys.stdout.write(line.decode())
        sys.stdout.flush()
        if "result" in json.loads(line):
            return
        answer = await asyncio.to_thread(sys.stdin.readline)
        writer.write(answer.encode())
        await writer.drain()
    raise ConnectionError("the browser runner closed before the cell finished")


def main() -> None:
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    serving = modes.add_parser("serve")
    serving.add_argument("conversation", help="named so a newer runner can end this one")
    serving.add_argument("session")
    serving.add_argument("--idle-seconds", type=float, required=True)
    modes.add_parser("cell").add_argument("session")
    args = parser.parse_args()
    if args.mode == "serve":
        asyncio.run(serve(args.session, args.idle_seconds))
    else:
        asyncio.run(cell(args.session))


if __name__ == "__main__":
    main()
