"""The docker call's entrypoint takes its secret and files from stdin, then execs the call."""

import os
from pathlib import Path
import stat

import pytest

from app.services.connectors.scripts import docker_entrypoint
from app.services.connectors.scripts.docker_entrypoint import (
    FILE_MODE,
    encode_payload,
    payload_file,
)

_TOKEN = "gho_entrypoint-token-0123456789"  # pragma: allowlist secret


class _Execed(Exception):
    """Stands in for os.execvp, which never returns."""


def test_main_applies_the_payload_from_stdin_then_execs_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts = tmp_path / ".config" / "gh" / "hosts.yml"
    stdin = tmp_path / "stdin"
    stdin.write_text(
        encode_payload({"GH_TOKEN": _TOKEN}, [payload_file(str(hosts), b"oauth_token: x")])
    )
    monkeypatch.delenv(docker_entrypoint.PROXY_ENV, raising=False)
    monkeypatch.setenv("GH_TOKEN", "unset")
    execed: list[tuple[str, list[str], str]] = []

    def execvp(file: str, args: list[str]) -> None:
        execed.append((file, list(args), os.environ["GH_TOKEN"]))
        raise _Execed

    monkeypatch.setattr(docker_entrypoint.os, "execvp", execvp)
    with stdin.open() as handle:
        monkeypatch.setattr(docker_entrypoint.sys, "stdin", handle)
        with pytest.raises(_Execed):
            docker_entrypoint.main(["gh", "pr", "list"])

    assert execed == [("gh", ["gh", "pr", "list"], _TOKEN)]
    assert hosts.read_bytes() == b"oauth_token: x"
    assert stat.S_IMODE(hosts.stat().st_mode) == FILE_MODE
