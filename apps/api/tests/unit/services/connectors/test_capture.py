"""What a runner reads back of a CLI's login: regular files under the capture paths, never a link, within limits."""

from dataclasses import dataclass
import io
import tarfile
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from e2b import AsyncSandbox
from e2b.sandbox.filesystem.filesystem import FileType
import pytest

from app.constants.connectors import MAX_CAPTURE_BYTES, MAX_CAPTURE_FILES
from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.connectors import docker_runner, e2b_runner
from app.services.connectors.runner import CaptureLimitError, home_relative, kept_capture
from app.services.sandbox.local_sandbox import LocalSandboxError


def _tar(members: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buffer.getvalue()


async def test_docker_reads_each_regular_file_under_a_dir_and_skips_links_and_absent_paths() -> (
    None
):
    archive = _tar({"gh/hosts.yml": b"token", "gh/config.yml": b"v: 1"}, {"gh/link": "/etc/passwd"})
    calls: list[tuple[str, ...]] = []

    async def docker(*args: str, stdin: bytes | None = None) -> tuple[int, bytes, str]:
        del stdin
        calls.append(args)
        if args[1].endswith("/.config/gh"):
            return 0, archive, ""
        return 1, b"", "Error: Could not find the file /home/user/.netrc in container x"

    with patch.object(docker_runner, "run_docker", docker):
        captured = await docker_runner.capture("x", ("~/.netrc", "~/.config/gh"))

    assert captured == {"~/.config/gh/hosts.yml": b"token", "~/.config/gh/config.yml": b"v: 1"}
    assert calls == [
        ("cp", f"x:{SANDBOX_USER_HOME}/.netrc", "-"),
        ("cp", f"x:{SANDBOX_USER_HOME}/.config/gh", "-"),
    ]


async def test_docker_fails_loud_when_it_cannot_copy_for_another_reason() -> None:
    docker = AsyncMock(return_value=(1, b"", "Error response from daemon: no such container\n"))

    with (
        patch.object(docker_runner, "run_docker", docker),
        pytest.raises(LocalSandboxError) as failed,
    ):
        await docker_runner.capture("x", ("~/.config/gh",))

    assert str(failed.value) == (
        "docker cp failed for ~/.config/gh: Error response from daemon: no such container"
    )


@dataclass
class _Entry:
    path: str
    type: FileType
    symlink_target: str | None = None


class _Files:
    def __init__(self, entries: dict[str, _Entry], contents: dict[str, bytes]) -> None:
        self._entries = entries
        self._contents = contents
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def exists(self, path: str, **kwargs: Any) -> bool:
        self.calls.append(("exists", path, kwargs))
        return path in self._entries

    async def get_info(self, path: str, **kwargs: Any) -> _Entry:
        self.calls.append(("get_info", path, kwargs))
        return self._entries[path]

    async def list(self, path: str, **kwargs: Any) -> list[_Entry]:
        self.calls.append(("list", path, kwargs))
        return [e for p, e in self._entries.items() if p.startswith(f"{path}/")]

    async def read(self, path: str, **kwargs: Any) -> bytes:
        self.calls.append(("read", path, kwargs))
        return self._contents[path]


@dataclass
class _Sandbox:
    files: _Files


async def test_e2b_reads_files_under_a_dir_and_never_follows_a_link_its_cli_left() -> None:
    root = f"{SANDBOX_USER_HOME}/.config/gh"
    entries = {
        root: _Entry(root, FileType.DIR),
        f"{root}/hosts.yml": _Entry(f"{root}/hosts.yml", FileType.FILE),
        # E2B reports a link by its target's type; only symlink_target tells it apart.
        f"{root}/link": _Entry(f"{root}/link", FileType.FILE, symlink_target="/etc/passwd"),
        f"{root}/sub": _Entry(f"{root}/sub", FileType.DIR),
        f"{SANDBOX_USER_HOME}/.netrc": _Entry(
            f"{SANDBOX_USER_HOME}/.netrc", FileType.FILE, symlink_target="/etc/shadow"
        ),
        f"{SANDBOX_USER_HOME}/.sock": _Entry(f"{SANDBOX_USER_HOME}/.sock", FileType.SYMLINK),
        f"{SANDBOX_USER_HOME}/.npmrc": _Entry(f"{SANDBOX_USER_HOME}/.npmrc", FileType.FILE),
    }
    contents = {f"{root}/hosts.yml": b"token", f"{SANDBOX_USER_HOME}/.npmrc": b"//r:_authToken=t"}
    files = _Files(entries, contents)
    sandbox = cast(AsyncSandbox, _Sandbox(files))

    captured = await e2b_runner.capture(
        sandbox, ("~/.absent", "~/.netrc", "~/.sock", "~/.npmrc", "~/.config/gh")
    )

    assert captured == {"~/.npmrc": b"//r:_authToken=t", "~/.config/gh/hosts.yml": b"token"}
    user = {"user": "user"}
    home = SANDBOX_USER_HOME
    assert files.calls == [
        ("exists", f"{home}/.absent", user),
        ("exists", f"{home}/.netrc", user),
        ("get_info", f"{home}/.netrc", user),
        ("exists", f"{home}/.sock", user),
        ("get_info", f"{home}/.sock", user),
        ("exists", f"{home}/.npmrc", user),
        ("get_info", f"{home}/.npmrc", user),
        ("read", f"{home}/.npmrc", {"format": "bytes", **user}),
        ("exists", root, user),
        ("get_info", root, user),
        ("list", root, {"depth": 8, **user}),
        ("read", f"{root}/hosts.yml", {"format": "bytes", **user}),
    ]


def test_a_login_that_wrote_too_much_is_refused_rather_than_kept_in_part() -> None:
    with pytest.raises(CaptureLimitError) as too_many:
        kept_capture((f"~/.x/{i}", b"") for i in range(MAX_CAPTURE_FILES + 1))
    with pytest.raises(CaptureLimitError) as too_big:
        kept_capture([("~/.x/big", b"x" * (MAX_CAPTURE_BYTES + 1))])

    assert str(too_many.value) == f"the login wrote more than {MAX_CAPTURE_FILES} files"
    assert str(too_big.value) == "the login wrote more than 512 KB"


def test_a_login_right_at_the_limits_is_kept_whole() -> None:
    files = [(f"~/.x/{i}", b"") for i in range(MAX_CAPTURE_FILES - 1)]
    files.append(("~/.x/big", b"x" * MAX_CAPTURE_BYTES))

    assert kept_capture(files) == dict(files)


def test_a_capture_path_is_read_relative_to_the_runner_home() -> None:
    assert home_relative("~/.config/gh") == ".config/gh"
    with pytest.raises(ValueError) as refused:
        home_relative("/etc/passwd")

    assert str(refused.value) == "a capture path starts with ~/, got '/etc/passwd'"
