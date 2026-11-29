"""A stand-in docker CLI for the self-host connector runner, behind local_sandbox's spawn seam."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
import os
import sys
from types import SimpleNamespace

import pytest

from app.services.connectors import docker_egress, docker_runner
from app.services.sandbox import local_sandbox

# expiry_labels reads the wall clock; frozen here so a test can name every label.
FROZEN_NOW = 1_700_000_000


@dataclass(frozen=True)
class Spawned:
    """One docker invocation: its args after "docker", its stdin, and the env it added."""

    args: list[str]
    stdin: bytes | None
    extra_env: Mapping[str, str]


@dataclass
class FakeDocker:
    """Answer docker commands by args prefix; run a container's body as a real python process.

    A call container (run --name) runs call_body and an install container (run --interactive)
    runs install_body, each with the stdin and env docker would hand it. rm -f of a running
    call container kills it, as docker does.
    """

    call_body: str = "pass"
    install_body: str = "import sys; sys.stdin.read()"
    # A login's command (exec --interactive), when a test gives it one; else it answers by prefix.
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

    def _answer_for(self, args: list[str]) -> tuple[int, str | bytes, str | bytes]:
        matches = [p for p in self._answers if tuple(args[: len(p)]) == p]
        return self._answers[max(matches, key=len)] if matches else (0, "", "")

    def _reply(self, args: list[str]) -> str:
        rc, stdout, stderr = self._answer_for(args)
        out, err = (s.encode() if isinstance(s, str) else s for s in (stdout, stderr))
        return (
            f"import sys; sys.stdout.buffer.write({out!r}); sys.stderr.buffer.write({err!r}); "
            f"sys.exit({rc})"
        )

    async def spawn(
        self,
        argv: list[str],
        *,
        stdin: bytes | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> asyncio.subprocess.Process:
        assert argv[0] == "docker"
        args = argv[1:]
        self.spawned.append(Spawned(args, stdin, dict(extra_env or {})))
        removed = args[:2] == ["rm", "-f"] and self._answer_for(args)[0] == 0
        if removed and args[2] in self._running:
            container = self._running.pop(args[2])
            if container.returncode is None:
                container.kill()
        if args[:2] == ["run", "--name"]:
            body = self.call_body
        elif args[:2] == ["run", "--interactive"]:
            body = self.install_body
        elif args[:2] == ["exec", "--interactive"] and self.login_body is not None:
            body = self.login_body
        else:
            body = self._reply(args)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            body,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **extra_env} if extra_env else None,
        )
        self._procs.append(proc)
        if args[:2] == ["run", "--name"]:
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
    monkeypatch.setattr(docker_runner, "_swept", asyncio.Event())
    monkeypatch.setattr(docker_runner, "_build_locks", {})
    monkeypatch.setattr(docker_egress, "time", SimpleNamespace(time=lambda: FROZEN_NOW))
    yield docker
    await docker.close()
