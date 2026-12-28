"""A stand-in docker CLI for the self-host connector runner, behind local_sandbox's spawn seam."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import sys
import time
from types import SimpleNamespace

import pytest

from app.services.connectors import docker_egress, docker_runner
from app.services.sandbox import local_sandbox

# expiry_labels reads the wall clock; frozen here so a test can name every label.
FROZEN_NOW = 1_700_000_000


@dataclass(frozen=True)
class Spawned:
    """One docker invocation: its args after "docker" and its stdin."""

    args: list[str]
    stdin: bytes | None


class _Stdin:
    """An answered command's stdin: it reads nothing."""

    def write(self, data: bytes) -> None:
        del data

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None


class _Answered:
    """A docker command that already ended with a canned answer, with no process behind it."""

    def __init__(self, returncode: int, stdout: bytes, stderr: bytes) -> None:
        self.returncode = returncode
        self.stdin = _Stdin()
        self.stdout, self.stderr = asyncio.StreamReader(), asyncio.StreamReader()
        for stream, data in ((self.stdout, stdout), (self.stderr, stderr)):
            stream.feed_data(data)
            stream.feed_eof()

    async def communicate(self, stdin: bytes | None = None) -> tuple[bytes, bytes]:
        del stdin
        return await self.stdout.read(), await self.stderr.read()

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        return None


@dataclass
class FakeDocker:
    """Answer docker commands by args prefix; run a container's body as a real python process.

    A call container runs call_body and an install container runs install_body, each with the
    stdin docker would hand it. kill or rm -f of a running call container ends it, as docker does.
    """

    call_body: str = "pass"
    install_body: str = "import sys; sys.stdin.read()"
    # A login's command (exec --interactive, not its payload write), when a test gives it one.
    login_body: str | None = None
    spawned: list[Spawned] = field(default_factory=list)
    _answers: dict[tuple[str, ...], tuple[int, str | bytes, str | bytes]] = field(
        default_factory=dict
    )
    _running: dict[str, asyncio.subprocess.Process] = field(default_factory=dict)
    _procs: list[asyncio.subprocess.Process] = field(default_factory=list)

    def answer(
        self, *prefix: str, rc: int = 0, stdout: str | bytes = "", stderr: str | bytes = ""
    ) -> None:
        self._answers[prefix] = (rc, stdout, stderr)

    def commands(self) -> list[list[str]]:
        return [spawn.args for spawn in self.spawned]

    def ran(self, *prefix: str) -> list[Spawned]:
        return [s for s in self.spawned if tuple(s.args[: len(prefix)]) == prefix]

    def containers(self, role: str) -> list[Spawned]:
        """Every run of a foreground container labelled with this role: "call" or "install"."""
        return [s for s in self.ran("run", "--interactive") if f"gaia.connector={role}" in s.args]

    def _answer_for(self, args: list[str]) -> tuple[int, str | bytes, str | bytes]:
        matches = [p for p in self._answers if tuple(args[: len(p)]) == p]
        return self._answers[max(matches, key=len)] if matches else (0, "", "")

    def _reply(self, args: list[str]) -> "_Answered":
        rc, stdout, stderr = self._answer_for(args)
        out, err = (s.encode() if isinstance(s, str) else s for s in (stdout, stderr))
        return _Answered(rc, out, err)

    async def spawn(
        self, argv: list[str], *, stdin: bytes | None = None
    ) -> "asyncio.subprocess.Process | _Answered":
        assert argv[0] == "docker"
        args = argv[1:]
        spawned = Spawned(args, stdin)
        self.spawned.append(spawned)
        ends_it = args[:2] == ["rm", "-f"] or args[0] == "kill"
        if ends_it and self._answer_for(args)[0] == 0 and args[-1] in self._running:
            container = self._running.pop(args[-1])
            if container.returncode is None:
                container.kill()
        is_call = spawned in self.containers("call")
        payload_write = docker_runner._ENTRYPOINT_PATH in args
        if is_call:
            body = self.call_body
        elif spawned in self.containers("install"):
            body = self.install_body
        elif args[:2] == ["exec", "--interactive"] and self.login_body and not payload_write:
            body = self.login_body
        else:
            return self._reply(args)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            body,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._procs.append(proc)
        if is_call:
            self._running[args[args.index("--name") + 1]] = proc
        return proc

    async def close(self) -> None:
        for proc in self._procs:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()


@pytest.fixture
async def fake_docker(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeDocker]:
    """Route every docker command the connector runner makes to a FakeDocker, from a fresh process."""
    docker = FakeDocker()
    monkeypatch.setattr(local_sandbox, "spawn_process", docker.spawn)
    monkeypatch.setattr(docker_runner, "spawn_process", docker.spawn)
    monkeypatch.setattr(docker_runner, "_sweeper", docker_runner._Sweeper())
    monkeypatch.setattr(docker_runner, "_build_locks", {})
    monkeypatch.setattr(docker_egress, "time", SimpleNamespace(time=lambda: FROZEN_NOW))
    monkeypatch.setattr(
        docker_runner,
        "time",
        SimpleNamespace(time=lambda: FROZEN_NOW, monotonic=time.monotonic),
    )
    yield docker
    await docker.close()


@pytest.fixture(autouse=True)
def _own_redis(fake_redis: object) -> None:
    """Give every test its own Redis: a user's runner slots and the install cache live there."""
