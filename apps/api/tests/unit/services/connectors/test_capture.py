"""What a runner reads back of a CLI's login: regular files under the capture paths, never a link, within limits."""

from dataclasses import dataclass
import io
import tarfile
from typing import Any, cast

from e2b import AsyncSandbox
from e2b.sandbox.filesystem.filesystem import FileType
import pytest

from app.constants.connectors import MAX_CAPTURE_BYTES, MAX_CAPTURE_FILES
from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.connectors import docker_runner, e2b_runner
from app.services.connectors.runner import CaptureLimitError, check_capture_sizes, home_relative
from app.services.sandbox.local_sandbox import LocalSandboxError
from tests.unit.services.connectors.conftest import FakeDocker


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


async def test_docker_reads_each_regular_file_under_a_dir_and_skips_links_and_absent_paths(
    fake_docker: FakeDocker,
) -> None:
    archive = _tar({"gh/hosts.yml": b"token", "gh/config.yml": b"v: 1"}, {"gh/link": "/etc/passwd"})
    fake_docker.answer("cp", f"x:{SANDBOX_USER_HOME}/.config/gh", stdout=archive)
    fake_docker.answer(
        "cp",
        f"x:{SANDBOX_USER_HOME}/.netrc",
        rc=1,
        stderr="Error: Could not find the file /home/user/.netrc in container x",
    )

    captured = await docker_runner.capture("x", ("~/.netrc", "~/.config/gh"))

    assert captured == {"~/.config/gh/hosts.yml": b"token", "~/.config/gh/config.yml": b"v: 1"}
    assert fake_docker.commands() == [
        ["cp", f"x:{SANDBOX_USER_HOME}/.netrc", "-"],
        ["cp", f"x:{SANDBOX_USER_HOME}/.config/gh", "-"],
    ]


async def test_docker_fails_loud_when_it_cannot_copy_for_another_reason(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("cp", rc=1, stderr="Error response from daemon: no such container\n")

    with pytest.raises(LocalSandboxError) as failed:
        await docker_runner.capture("x", ("~/.config/gh",))

    assert str(failed.value) == (
        "docker cp failed for ~/.config/gh: Error response from daemon: no such container"
    )


async def test_docker_reads_an_archive_that_comes_in_pieces_up_to_exactly_the_limit(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _tar({"gh/hosts.yml": b"token"})
    monkeypatch.setattr(docker_runner, "MAX_CAPTURE_BYTES", 1000)
    monkeypatch.setattr(docker_runner, "_MAX_ARCHIVE_BYTES", len(archive))
    fake_docker.answer("cp", stdout=archive)

    assert await docker_runner.capture("x", ("~/.config/gh",)) == {
        "~/.config/gh/hosts.yml": b"token"
    }


async def test_docker_words_that_are_not_utf8_still_say_why_a_copy_failed(
    fake_docker: FakeDocker,
) -> None:
    fake_docker.answer("cp", rc=1, stderr=b"daemon \xff gone")

    with pytest.raises(LocalSandboxError, match="daemon \ufffd gone"):
        await docker_runner.capture("x", ("~/.config/gh",))


async def test_docker_stops_copying_a_file_far_past_the_limit(
    fake_docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(docker_runner, "_MAX_ARCHIVE_BYTES", 1000)
    fake_docker.answer("cp", stdout=b"x" * 1001)

    with pytest.raises(CaptureLimitError) as refused:
        await docker_runner.capture("x", ("~/.tool/huge",))

    assert str(refused.value) == "the login wrote more than 512 KB"


@dataclass
class _Entry:
    path: str
    type: FileType
    symlink_target: str | None = None
    size: int = 0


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
        ("exists", root, user),
        ("get_info", root, user),
        ("list", root, {"depth": 8, **user}),
        ("read", f"{home}/.npmrc", {"format": "bytes", **user}),
        ("read", f"{root}/hosts.yml", {"format": "bytes", **user}),
    ]


async def test_e2b_refuses_a_login_past_the_limit_before_reading_any_of_it() -> None:
    path = f"{SANDBOX_USER_HOME}/.tool"
    files = _Files({path: _Entry(path, FileType.FILE, size=MAX_CAPTURE_BYTES + 1)}, {})

    with pytest.raises(CaptureLimitError):
        await e2b_runner.capture(cast(AsyncSandbox, _Sandbox(files)), ("~/.tool",))

    assert "read" not in {name for name, _, _ in files.calls}


def test_a_login_that_wrote_too_much_is_refused_rather_than_kept_in_part() -> None:
    with pytest.raises(CaptureLimitError) as too_many:
        check_capture_sizes([0] * (MAX_CAPTURE_FILES + 1))
    with pytest.raises(CaptureLimitError) as too_big:
        check_capture_sizes([MAX_CAPTURE_BYTES, 1])

    assert str(too_many.value) == f"the login wrote more than {MAX_CAPTURE_FILES} files"
    assert str(too_big.value) == "the login wrote more than 512 KB"


def test_a_login_right_at_the_limits_is_kept_whole() -> None:
    check_capture_sizes([0] * (MAX_CAPTURE_FILES - 1) + [MAX_CAPTURE_BYTES])


def test_a_capture_path_is_read_relative_to_the_runner_home() -> None:
    assert home_relative("~/.config/gh") == ".config/gh"
    with pytest.raises(ValueError) as refused:
        home_relative("/etc/passwd")

    assert str(refused.value) == "a capture path starts with ~/, got '/etc/passwd'"
