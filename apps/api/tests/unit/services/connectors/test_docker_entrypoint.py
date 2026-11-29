"""The docker call's entrypoint: the payload lands as private files and env, then argv replaces it."""

from collections.abc import Iterator
from dataclasses import dataclass
import os
from pathlib import Path
import socket
import stat
import sys
import threading
import time

import pytest

from app.services.connectors.scripts import docker_entrypoint
from app.services.connectors.scripts.docker_entrypoint import (
    PAYLOAD_ENV,
    PROXY_ENV,
    PayloadFile,
    encode_payload,
    main,
    proxy_ready,
)

_SECRET = "ghp_entrypoint_secret"  # pragma: allowlist secret


@dataclass(frozen=True)
class _Exec:
    """What os.execvp was handed, and the process state the new program would have inherited."""

    file: str
    argv: list[str]
    env: dict[str, str]
    stdin: bytes


class _Replaced(Exception):
    """Stands in for the process image being replaced, which never returns."""


@pytest.fixture
def execs(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[_Exec]]:
    """Replace os.execvp, the one call that leaves this process, and give it a stdin to close."""
    seen: list[_Exec] = []
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"host stdin")
    os.close(write_fd)
    stdin = os.fdopen(read_fd, "rb")

    def execvp(file: str, argv: list[str]) -> None:
        seen.append(_Exec(file, list(argv), dict(os.environ), os.read(read_fd, 64)))
        raise _Replaced

    monkeypatch.setattr(docker_entrypoint.os, "execvp", execvp)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.delenv(PROXY_ENV, raising=False)
    yield seen
    stdin.close()


def _hand_over(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], files: list[PayloadFile]
) -> None:
    """Put the payload where docker forwards it; the env it sets is undone after the test."""
    for name in env:
        monkeypatch.setenv(name, "unset-by-the-test")
        monkeypatch.delenv(name)
    monkeypatch.setenv(PAYLOAD_ENV, encode_payload(env, files))


def test_the_call_runs_with_its_env_and_private_files_and_no_payload_or_stdin(
    monkeypatch: pytest.MonkeyPatch, execs: list[_Exec], tmp_path: Path
) -> None:
    hosts = tmp_path / "home" / ".config" / "gh" / "hosts.yml"
    _hand_over(
        monkeypatch,
        {"GH_TOKEN": _SECRET},
        [PayloadFile(path=str(hosts), content=f"oauth_token: {_SECRET}\n")],
    )

    with pytest.raises(_Replaced):
        main(["gh", "api", "user"])

    (ran,) = execs
    assert (ran.file, ran.argv) == ("gh", ["gh", "api", "user"])
    assert ran.env["GH_TOKEN"] == _SECRET
    assert PAYLOAD_ENV not in ran.env
    assert ran.stdin == b""
    assert hosts.read_text() == f"oauth_token: {_SECRET}\n"
    assert stat.S_IMODE(hosts.stat().st_mode) == 0o600
    assert stat.S_IMODE(hosts.parent.stat().st_mode) == 0o700


def test_a_file_already_there_is_replaced_whole(
    monkeypatch: pytest.MonkeyPatch, execs: list[_Exec], tmp_path: Path
) -> None:
    netrc = tmp_path / ".netrc"
    netrc.write_text("a much longer stale credential line\n")
    _hand_over(monkeypatch, {}, [PayloadFile(path=str(netrc), content="new\n")])

    with pytest.raises(_Replaced):
        main(["true"])

    assert netrc.read_text() == "new\n"


def test_no_command_is_a_usage_error(
    execs: list[_Exec], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([]) == 2
    assert capsys.readouterr().err == "docker_entrypoint.py: no command to run\n"
    assert execs == []


def test_a_missing_executable_exits_127_naming_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], execs: list[_Exec]
) -> None:
    def missing(file: str, argv: list[str]) -> None:
        raise FileNotFoundError(file)

    monkeypatch.setattr(docker_entrypoint.os, "execvp", missing)
    _hand_over(monkeypatch, {}, [])

    assert main(["nope", "--x"]) == 127
    assert capsys.readouterr().err == "nope: command not found\n"


@pytest.fixture
def listener() -> Iterator[int]:
    server = socket.create_server(("127.0.0.1", 0))
    try:
        yield server.getsockname()[1]
    finally:
        server.close()


def _closed_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


def test_the_call_waits_for_its_proxy_and_then_runs(
    monkeypatch: pytest.MonkeyPatch, execs: list[_Exec], listener: int
) -> None:
    _hand_over(monkeypatch, {PROXY_ENV: f"http://127.0.0.1:{listener}"}, [])

    with pytest.raises(_Replaced):
        main(["gh"])

    assert [ran.file for ran in execs] == ["gh"]


def test_a_proxy_that_never_comes_up_stops_the_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], execs: list[_Exec]
) -> None:
    monkeypatch.setattr(docker_entrypoint, "PROXY_READY_SECONDS", 0)
    proxy = f"http://127.0.0.1:{_closed_port()}"
    _hand_over(monkeypatch, {PROXY_ENV: proxy}, [])

    assert main(["gh"]) == 3
    assert capsys.readouterr().err == f"docker_entrypoint.py: egress proxy {proxy} never came up\n"
    assert execs == []


def test_a_proxy_that_comes_up_before_the_deadline_is_waited_for() -> None:
    port = _closed_port()
    servers: list[socket.socket] = []
    late = threading.Timer(0.3, lambda: servers.append(socket.create_server(("127.0.0.1", port))))
    late.start()
    try:
        assert proxy_ready(f"http://127.0.0.1:{port}", 5)
    finally:
        late.join()
        for server in servers:
            server.close()


def test_a_proxy_that_stays_down_is_given_up_on_at_the_deadline() -> None:
    started = time.monotonic()

    assert not proxy_ready(f"http://127.0.0.1:{_closed_port()}", 0.3)
    assert 0.3 <= time.monotonic() - started < 2
