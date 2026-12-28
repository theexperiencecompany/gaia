"""The user's sandbox as the browser runner reaches it, run as processes on this machine.

The stack's API runs every browser_python cell through the real runner
(scripts/sandbox_browser) and the real browser-use, attached to the host's gated
CDP route; only E2B's transport is replaced. Commands run under bash with the
sandbox's home (/home/user) moved to a directory of the user's own, and the
pinned browser-use comes from one venv the stack installs once and links in, so
the runner's install step finds it already there.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import signal
import tempfile
from typing import TypedDict, Unpack

from e2b import CommandExitException

from app.constants.browser_sandbox import (
    BROWSER_USE_VERSION,
    SANDBOX_BROWSER_HOME,
    SANDBOX_BROWSER_VENV,
)

#: Where the stack's API finds the directory its users' sandboxes live in.
SANDBOX_ROOT_ENV = "BROWSER_STACK_SANDBOX_ROOT"
#: Where it finds the venv holding the pinned browser-use.
SANDBOX_VENV_ENV = "BROWSER_STACK_SANDBOX_VENV"
_SANDBOX_HOME = str(SANDBOX_BROWSER_HOME.parent)
#: Where browser-use's harness puts its daemon's socket.
_RUNTIME_DIR_ENV = "BH_RUNTIME_DIR"
_READ_BYTES = 65536


@dataclass(frozen=True)
class CommandResult:
    stdout: str
    stderr: str
    exit_code: int


class CommandFailed(RuntimeError):
    """A foreground command exited non-zero, as E2B raises it."""


class _Handle:
    """A background command: its stdin, its stdout read into on_stdout, its exit as E2B reports it."""

    def __init__(
        self, process: asyncio.subprocess.Process, on_stdout: Callable[[str], None] | None
    ) -> None:
        self._process = process
        self._stderr: list[str] = []
        self._reader = asyncio.create_task(self._read(on_stdout))

    async def _read(self, on_stdout: Callable[[str], None] | None) -> None:
        async def pump(stream: asyncio.StreamReader | None, into: Callable[[str], None]) -> None:
            while stream is not None and (chunk := await stream.read(_READ_BYTES)):
                into(chunk.decode(errors="replace"))

        await asyncio.gather(
            pump(self._process.stdout, on_stdout or (lambda _chunk: None)),
            pump(self._process.stderr, self._stderr.append),
        )

    async def wait(self) -> CommandResult:
        """Return once the command exits and its output is read; raise E2B's exception on a non-zero exit."""
        await self._reader
        code = await self._process.wait()
        stderr = "".join(self._stderr)
        if code:
            raise CommandExitException(stdout="", stderr=stderr, exit_code=code, error=None)
        return CommandResult("", stderr, code)

    async def send_stdin(self, data: str) -> None:
        if self._process.stdin is None:
            raise RuntimeError("this command was started without stdin")
        self._process.stdin.write(data.encode())
        await self._process.stdin.drain()

    async def disconnect(self) -> None:
        self._reader.cancel()
        with suppress(asyncio.CancelledError):
            await self._reader

    async def kill(self) -> bool:
        await self.disconnect()
        if self._process.returncode is not None:
            return False
        with suppress(ProcessLookupError):
            os.killpg(self._process.pid, signal.SIGKILL)
        await self._process.wait()
        return True


class _Files:
    def __init__(self, sandbox: HostSandbox) -> None:
        self._sandbox = sandbox

    async def write(self, path: str, data: str) -> None:
        target = Path(self._sandbox.local(path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data)


class _Options(TypedDict, total=False):
    """The keywords of E2B's commands.run the runner uses; user names nobody here, the host has one."""

    background: bool
    stdin: bool
    envs: dict[str, str]
    on_stdout: Callable[[str], None]
    timeout: float | None
    user: str | None


class _Commands:
    def __init__(self, sandbox: HostSandbox) -> None:
        self._sandbox = sandbox

    async def run(self, cmd: str, **options: Unpack[_Options]) -> CommandResult | _Handle:
        process = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            self._sandbox.local(cmd),
            cwd=self._sandbox.root,
            env={
                **os.environ,
                "HOME": str(self._sandbox.root),
                _RUNTIME_DIR_ENV: str(self._sandbox.runtime_dir),
                **(options.get("envs") or {}),
            },
            stdin=asyncio.subprocess.PIPE if options.get("stdin") else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        if options.get("background"):
            return _Handle(process, options.get("on_stdout"))
        async with asyncio.timeout(options.get("timeout", 60) or None):
            out, err = await process.communicate()
        result = CommandResult(out.decode(errors="replace"), err.decode(errors="replace"), 0)
        if process.returncode:
            raise CommandFailed(f"{cmd!r} exited {process.returncode}: {result.stderr[-2000:]}")
        return result


class HostSandbox:
    """One user's sandbox: its home is root, and the stack's venv is its browser-use."""

    def __init__(self, root: Path, venv: Path) -> None:
        self.root = root
        # browser-use's daemon socket lives here; a home under pytest's temp dir is past
        # the 103-byte socket path limit macOS sets, E2B's /home/user is not.
        self.runtime_dir = (
            Path(tempfile.gettempdir()) / f"bh-{hashlib.sha256(bytes(root)).hexdigest()[:10]}"
        )
        self.runtime_dir.mkdir(mode=0o700, exist_ok=True)
        local_venv = Path(self.local(str(SANDBOX_BROWSER_VENV)))
        local_venv.parent.mkdir(parents=True, exist_ok=True)
        if not local_venv.exists():
            local_venv.symlink_to(venv, target_is_directory=True)
        self.files = _Files(self)
        self.commands = _Commands(self)

    def local(self, text: str) -> str:
        """Return text with the sandbox's home moved to this sandbox's root."""
        return text.replace(_SANDBOX_HOME, str(self.root))


@asynccontextmanager
async def acquire_host_sandbox(user_id: str) -> AsyncGenerator[HostSandbox]:
    """Yield the user's sandbox; the stack's API runs browser cells through it in place of E2B."""
    root = Path(os.environ[SANDBOX_ROOT_ENV]) / user_id
    root.mkdir(parents=True, exist_ok=True)
    yield HostSandbox(root, Path(os.environ[SANDBOX_VENV_ENV]))


async def install_browser_use(venv: Path) -> None:
    """Make venv hold the pinned browser-use, unless it already does."""
    python = venv / "bin" / "python"
    if python.exists():
        check = await asyncio.create_subprocess_exec(
            str(python),
            "-c",
            "import importlib.metadata as m; print(m.version('browser-use'))",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await check.communicate()
        if out.decode().strip() == BROWSER_USE_VERSION:
            return
    for argv in (
        ("uv", "venv", "--quiet", "--allow-existing", "--python", "3.12", str(venv)),
        (
            "uv",
            "pip",
            "install",
            "--quiet",
            "--python",
            str(python),
            f"browser-use=={BROWSER_USE_VERSION}",
        ),
    ):
        process = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await process.communicate()
        if process.returncode:
            raise RuntimeError(f"{' '.join(argv)} failed: {out.decode()[-2000:]}")
