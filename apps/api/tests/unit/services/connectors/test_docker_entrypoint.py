"""The docker call's entrypoint: the payload on stdin lands as private files and env, then argv replaces it."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
import io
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
    PROXY_ENV,
    PayloadFile,
    encode_payload,
    main,
    payload_file,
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
        seen.append(_Exec(file, list(argv), dict(os.environ), os.read(sys.stdin.fileno(), 64)))
        raise _Replaced

    monkeypatch.setattr("os.execvp", execvp)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.delenv(PROXY_ENV, raising=False)
    yield seen
    stdin.close()


_HandOver = Callable[[dict[str, str], list[PayloadFile]], None]


@pytest.fixture
def hand_over(monkeypatch: pytest.MonkeyPatch) -> Iterator[_HandOver]:
    """Write the payload to the entrypoint's stdin, as docker does; the env it sets is undone after."""
    opened: list[io.TextIOWrapper] = []

    def write(env: dict[str, str], files: list[PayloadFile]) -> None:
        for name in env:
            monkeypatch.setenv(name, "unset-by-the-test")
            monkeypatch.delenv(name)
        read_fd, write_fd = os.pipe()
        os.write(write_fd, encode_payload(env, files).encode())
        os.close(write_fd)
        stdin = os.fdopen(read_fd)
        opened.append(stdin)
        monkeypatch.setattr(sys, "stdin", stdin)

    yield write
    for stdin in opened:
        stdin.close()


def test_the_call_runs_with_its_env_and_private_files_and_no_payload_or_stdin(
    hand_over: _HandOver, execs: list[_Exec], tmp_path: Path
) -> None:
    hosts = tmp_path / "home" / ".config" / "gh" / "hosts.yml"
    hand_over(
        {"GH_TOKEN": _SECRET},
        [payload_file(str(hosts), f"oauth_token: {_SECRET}\n".encode())],
    )

    with pytest.raises(_Replaced):
        main(["gh", "api", "user"])

    (ran,) = execs
    assert (ran.file, ran.argv) == ("gh", ["gh", "api", "user"])
    assert ran.env["GH_TOKEN"] == _SECRET
    assert ran.stdin == b""
    assert hosts.read_text() == f"oauth_token: {_SECRET}\n"
    assert stat.S_IMODE(hosts.stat().st_mode) == 0o600
    assert stat.S_IMODE(hosts.parent.stat().st_mode) == 0o700


def test_a_file_already_there_is_replaced_whole(
    hand_over: _HandOver, execs: list[_Exec], tmp_path: Path
) -> None:
    netrc = tmp_path / ".netrc"
    netrc.write_text("a much longer stale credential line\n")
    hand_over({}, [payload_file(str(netrc), b"new\n")])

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
    monkeypatch: pytest.MonkeyPatch,
    hand_over: _HandOver,
    capsys: pytest.CaptureFixture[str],
    execs: list[_Exec],
) -> None:
    def missing(file: str, argv: list[str]) -> None:
        raise FileNotFoundError(file)

    monkeypatch.setattr("os.execvp", missing)
    hand_over({}, [])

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
    hand_over: _HandOver, execs: list[_Exec], listener: int
) -> None:
    hand_over({PROXY_ENV: f"http://127.0.0.1:{listener}"}, [])

    with pytest.raises(_Replaced):
        main(["gh"])

    assert [ran.file for ran in execs] == ["gh"]


def test_a_proxy_that_never_comes_up_stops_the_call(
    monkeypatch: pytest.MonkeyPatch,
    hand_over: _HandOver,
    capsys: pytest.CaptureFixture[str],
    execs: list[_Exec],
) -> None:
    monkeypatch.setattr(docker_entrypoint, "PROXY_READY_SECONDS", 0)
    proxy = f"http://127.0.0.1:{_closed_port()}"
    hand_over({PROXY_ENV: proxy}, [])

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
