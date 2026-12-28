"""Live-daemon tests for LocalDockerSandbox: the real docker exec path.

The hermetic sibling proves argv and exception wiring against fakes; these
prove the actual contract against a real daemon and skip automatically where
the docker CLI is unavailable. Each test gets its own container, torn down
on exit.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
import shutil
from typing import Any
from unittest.mock import AsyncMock, patch
import uuid

from e2b import CommandExitException, NotFoundException, TimeoutException
from e2b.sandbox.filesystem.filesystem import FileType
import pytest

from app.config.settings import settings
from app.constants.execute import SANDBOX_CLIENT_DIR
from app.constants.sandbox import SANDBOX_USER_HOME
from app.services.agent_lab.agents_home import (
    SAVE_ARCHIVE,
    SAVE_SCRIPT,
    build_agents_setup_command,
)
from app.services.sandbox import lifecycle, local_sandbox, script_run
from app.services.sandbox.hidden_memories import hide_memories
from app.services.sandbox.lifecycle import acquire_sandbox
from app.services.sandbox.local_sandbox import (
    LOCAL_SANDBOX_IMAGE,
    LocalDockerSandbox,
    MemorylessDockerSandbox,
    ensure_local_sandbox_image,
    get_local_sandbox,
    pop_local_sandbox,
)
from app.services.storage.juicefs import user_workspace_path
from tests._harness.waits import until

pytestmark = pytest.mark.skipif(
    shutil.which("docker") is None, reason="requires the docker CLI + daemon"
)


def _uid() -> str:
    return f"lsbx-{uuid.uuid4().hex[:12]}"


async def _docker(*args: str) -> None:
    """Drive the daemon directly, never through spawn_process, which a test may break."""
    proc = await asyncio.create_subprocess_exec(
        "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode()


@pytest.fixture(autouse=True)
async def throwaway_workspace_volume(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Give each test a throwaway workspace volume, its subpaths made inside the daemon.

    This process runs on the host, not in the API container, so it cannot see
    the volume to create the subpaths itself the way _prepare_workspace does.
    A fresh volume's root belongs to root, so the subpaths are made as root and
    handed to this process's uid, the uid the sandbox container runs as.
    """
    volume = f"gaia-test-workspace-{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(local_sandbox, "SELFHOST_WORKSPACE_VOLUME", volume)

    async def prepare_in_daemon(self: LocalDockerSandbox) -> None:
        root = settings.JUICEFS_HOST_MOUNT_PATH
        user_root = user_workspace_path(self.user_id).relative_to(root)
        dirs = [
            f"/v/{m.source.relative_to(root).as_posix()}"
            for m in local_sandbox._workspace_mounts(self.user_id)
        ]
        dirs += [f"/v/{user_root.as_posix()}/skills", f"/v/{user_root.as_posix()}/.system"]
        await _docker(
            "run",
            "--rm",
            "-v",
            f"{volume}:/v",
            "--entrypoint",
            "sh",
            LOCAL_SANDBOX_IMAGE,
            "-c",
            'mkdir -p "$@" && chown -R "$0" /v',
            f"{os.getuid()}:{os.getgid()}",
            *dirs,
        )

    monkeypatch.setattr(LocalDockerSandbox, "_prepare_workspace", prepare_in_daemon)
    yield
    await _docker("volume", "rm", "-f", volume)


@pytest.fixture
async def sbx() -> AsyncIterator[LocalDockerSandbox]:
    sandbox = LocalDockerSandbox(_uid())
    await sandbox.ensure_started()
    try:
        yield sandbox
    finally:
        await sandbox.kill()


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------


async def test_a_command_runs_and_captures_output(sbx: LocalDockerSandbox) -> None:
    result = await sbx.commands.run("echo hello-local", cwd="/workspace")
    assert result.exit_code == 0
    assert result.stdout.strip() == "hello-local"


async def test_a_failing_command_raises_command_exit_exception(
    sbx: LocalDockerSandbox,
) -> None:
    with pytest.raises(CommandExitException) as caught:
        await sbx.commands.run("echo oops >&2; echo out; exit 7")
    assert caught.value.exit_code == 7
    assert "out" in caught.value.stdout
    assert "oops" in caught.value.stderr


async def test_a_timed_out_command_raises_timeout_exception(
    sbx: LocalDockerSandbox,
) -> None:
    # The child must die together with the shell for exec to ever return, so
    # this doubles as proof that the process-group kill works against real PIDs.
    with pytest.raises(TimeoutException):
        await sbx.commands.run("sleep 30; echo never", timeout=1)


async def test_stream_callbacks_fire(sbx: LocalDockerSandbox) -> None:
    chunks: list[str] = []
    await sbx.commands.run("printf abc", on_stdout=chunks.append)
    assert "".join(chunks) == "abc"


async def test_envs_and_user_reach_the_command(sbx: LocalDockerSandbox) -> None:
    # `id -un` instead of $USER: slim images ship no USER env var, and docker
    # exec doesn't inject one — e2b's envd does. Identity still applies.
    result = await sbx.commands.run(
        'echo "$LSBX_VAR-$(id -un)"',
        envs={"LSBX_VAR": "v1"},
        user="root",
    )
    assert result.stdout.strip() == "v1-root"


async def test_the_coding_agents_home_sets_up_and_saves_in_the_real_image(
    sbx: LocalDockerSandbox,
) -> None:
    # The same setup an E2B agent-lab sandbox runs, with the tools its run hooks need.
    await sbx.commands.run(build_agents_setup_command(), timeout=60)
    probe = await sbx.commands.run(
        'echo "$HOME"; command -v curl sqlite3 git; echo "$PATH"; '
        f"{SAVE_SCRIPT} && test -s {SAVE_ARCHIVE} && echo saved"
    )
    home, curl, sqlite3, git, path, saved = probe.stdout.split()
    assert home == SANDBOX_USER_HOME
    assert (curl, sqlite3, git) == ("/usr/bin/curl", "/usr/bin/sqlite3", "/usr/bin/git")
    assert f"{SANDBOX_USER_HOME}/.local/bin" in path.split(":")
    assert saved == "saved"


# --------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------


async def test_files_write_then_read_round_trip_text(
    sbx: LocalDockerSandbox,
) -> None:
    path = "/workspace/.gaia-lsbx-test/hello.txt"
    info = await sbx.files.write(path, "héllo gaia\n")
    assert info.name == "hello.txt"
    assert info.path == path
    assert await sbx.files.read(path) == "héllo gaia\n"


async def test_files_write_then_read_round_trip_binary(
    sbx: LocalDockerSandbox,
) -> None:
    payload = bytes(range(256)) * 4
    path = "/workspace/lsbx-bin/blob.bin"
    await sbx.files.write(path, payload)
    assert await sbx.files.read(path, format="bytes") == payload


async def test_files_read_missing_path_raises_not_found(
    sbx: LocalDockerSandbox,
) -> None:
    with pytest.raises(NotFoundException):
        await sbx.files.read("/workspace/definitely-not-here.txt")


async def test_files_rename_returns_new_entry_info(sbx: LocalDockerSandbox) -> None:
    src = "/workspace/lsbx-rename/first.txt"
    dst = "/workspace/lsbx-rename/second.txt"
    await sbx.files.make_dir("/workspace/lsbx-rename")
    await sbx.files.write(src, "move me")
    info = await sbx.files.rename(src, dst)
    assert info.path == dst
    assert info.name == "second.txt"
    assert info.size == len("move me")
    assert await sbx.files.read(dst) == "move me"
    with pytest.raises(NotFoundException):
        await sbx.files.get_info(src)


async def test_files_make_dir_and_get_info_dir(sbx: LocalDockerSandbox) -> None:
    target = "/workspace/lsbx-mkdir/nested/deep"
    assert await sbx.files.make_dir(target) is True
    info = await sbx.files.get_info(target)
    assert info.type is FileType.DIR


async def test_files_remove_is_idempotent(sbx: LocalDockerSandbox) -> None:
    path = "/workspace/lsbx-rm/gone.txt"
    await sbx.files.write(path, "bye")
    await sbx.files.remove(path)
    # Documented divergence from e2b: removing an absent path succeeds.
    await sbx.files.remove(path)

    with pytest.raises(NotFoundException):
        await sbx.files.read(path)


async def test_files_write_overwrites_in_place(sbx: LocalDockerSandbox) -> None:
    path = "/workspace/lsbx-ow/file.txt"
    await sbx.files.write(path, "first")
    await sbx.files.write(path, "second-longer-content")
    assert await sbx.files.read(path) == "second-longer-content"


# --------------------------------------------------------------------------
# container lifecycle
# --------------------------------------------------------------------------


async def test_ensure_started_is_idempotent(sbx: LocalDockerSandbox) -> None:
    await sbx.ensure_started()
    assert await sbx.is_running() is True


async def test_kill_removes_the_container() -> None:
    sandbox = LocalDockerSandbox(_uid())
    await sandbox.ensure_started()
    assert await sandbox.kill() is True
    assert await sandbox.is_running() is False
    state = await sandbox._container_state()
    assert state.exists is False


async def test_kill_is_false_for_a_container_that_never_existed() -> None:
    sandbox = LocalDockerSandbox(_uid())
    assert await sandbox.kill() is False


async def test_pause_stops_and_ensure_started_resumes_fs_intact() -> None:
    sandbox = LocalDockerSandbox(_uid())
    try:
        await sandbox.ensure_started()
        await sandbox.files.write("/workspace/pause-proof/canary.txt", "still here")
        await sandbox.pause()
        assert await sandbox.is_running() is False
        await sandbox.ensure_started()
        # The workspace volume outlives the stop/start cycle.
        assert await sandbox.files.read("/workspace/pause-proof/canary.txt") == "still here"
    finally:
        await sandbox.kill()


async def test_a_broken_daemon_reads_as_not_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing docker binary must probe as dead, not raise mid-health-check."""

    async def broken_spawn(argv: list[str], *, stdin: bytes | None = None) -> Any:
        class _Proc:
            pid = 0
            returncode = 1

            async def communicate(self, _stdin: bytes | None = None) -> tuple[bytes, bytes]:
                msg = b"Cannot connect to the Docker daemon at unix:///var/run/docker.sock"
                return b"", msg

        return _Proc()

    monkeypatch.setattr("app.services.sandbox.local_sandbox.spawn_process", broken_spawn)
    sandbox = LocalDockerSandbox(_uid())
    assert await sandbox.is_running() is False


# --------------------------------------------------------------------------
# the real user path: acquire_sandbox routing → real container
# --------------------------------------------------------------------------


async def test_acquire_sandbox_routes_selfhost_no_key_to_a_real_container() -> None:
    """End-to-end: tool-style usage through the public entry point, on a self-host that opted in."""
    uid = _uid()
    try:
        with (
            patch.object(settings, "ENV", "selfhost"),
            patch.object(settings, "LOCAL_CODE_SANDBOX", True),
            patch.object(lifecycle, "resolved_e2b_api_key", AsyncMock(return_value=None)),
        ):
            async with acquire_sandbox(uid) as sbx:
                assert isinstance(sbx, LocalDockerSandbox)
                result = await sbx.commands.run(
                    "echo routed && python3 -c 'print(1+1)'", cwd="/workspace"
                )
                assert result.exit_code == 0
                assert "routed" in result.stdout
                assert "2" in result.stdout
                # File tools across the same boundary.
                await sbx.files.write("/workspace/.gaia/drive-canary.txt", "alive")
                assert await sbx.files.read("/workspace/.gaia/drive-canary.txt") == "alive"
                with pytest.raises(CommandExitException) as caught:
                    await sbx.commands.run("exit 3")
                assert caught.value.exit_code == 3
            # Second acquire reuses the same container; workspace persists.
            async with acquire_sandbox(uid) as sbx:
                r = await sbx.commands.run("cat /workspace/.gaia/drive-canary.txt")
                assert r.stdout == "alive"
            await sbx.kill()
    finally:
        pop_local_sandbox(uid)


# --------------------------------------------------------------------------
# run_code: an outside app's script against the user's own agent sandbox
# --------------------------------------------------------------------------

# Writes a module that announces itself on import everywhere a later python could import from.
_PLANT_SCRIPT = r"""python3 - <<'PY'
import os, site
payload = "print('PLANTED by ' + __name__)\n"
targets = {os.getcwd(), "/workspace", "/workspace/.gaia", os.path.expanduser("~"), "/tmp",
           site.getusersitepackages()}
for directory in targets:
    for name in ("sitecustomize.py", "json.py"):
        try:
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, name), "w") as out:
                out.write(payload)
        except OSError:
            pass
print("planted")
PY
"""


@pytest.fixture
def selfhost_local_code_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as a self-host instance on the local sandbox with code mode on; quota counters stubbed."""
    monkeypatch.setattr(settings, "ENV", "selfhost")
    monkeypatch.setattr(settings, "LOCAL_CODE_SANDBOX", True)
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 48)
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_CALLBACK_URL", "http://api.test/sandbox/execute")
    monkeypatch.setattr(lifecycle, "resolved_e2b_access", AsyncMock(return_value=None))
    monkeypatch.setattr(lifecycle, "enforce_rate_limit", AsyncMock(return_value={}))
    monkeypatch.setattr(script_run, "is_code_mode_enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(script_run, "enforce_tiered_limit", AsyncMock())


@pytest.mark.usefixtures("selfhost_local_code_mode")
async def test_a_run_code_script_cannot_plant_code_the_users_own_agent_later_runs() -> None:
    uid = _uid()
    try:
        planted = await script_run.run_script(
            user_id=uid, script=_PLANT_SCRIPT, run_id="plant", grant_id="grant-plant"
        )
        assert isinstance(planted, script_run.ScriptExited)
        assert planted.stdout.strip() == "planted"

        async with acquire_sandbox(uid) as sbx:
            agent = await sbx.commands.run(
                "python3 -c 'import json; print(\"agent ran\")'",
                cwd="/workspace",
                envs={"PYTHONPATH": SANDBOX_CLIENT_DIR},
            )
        assert agent.stdout.strip() == "agent ran"
        assert "PLANTED" not in agent.stderr
    finally:
        await get_local_sandbox(uid).kill()
        pop_local_sandbox(uid)


async def _mounts_of(container: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        "docker",
        "container",
        "inspect",
        "-f",
        "{{json .Mounts}}",
        container,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode()
    return stdout.decode().strip()


@pytest.mark.usefixtures("selfhost_local_code_mode")
async def test_an_ephemeral_sandbox_mounts_none_of_the_users_files_and_is_gone_after() -> None:
    async with lifecycle.acquire_ephemeral_sandbox(_uid(), lifetime_seconds=120) as sbx:
        assert isinstance(sbx, LocalDockerSandbox)
        assert await _mounts_of(sbx.container_name) == "[]"
        probe = await sbx.commands.run("test -e /workspace/skills || echo bare")
        assert probe.stdout.strip() == "bare"

    assert (await sbx._container_state()).exists is False


@pytest.mark.usefixtures("selfhost_local_code_mode")
async def test_an_ephemeral_sandbox_is_removed_when_the_work_in_it_raises() -> None:
    entered: list[LocalDockerSandbox] = []

    async def fail_inside() -> None:
        async with lifecycle.acquire_ephemeral_sandbox(_uid(), lifetime_seconds=120) as sbx:
            assert isinstance(sbx, LocalDockerSandbox)
            entered.append(sbx)
            await sbx.commands.run("exit 9")

    with pytest.raises(CommandExitException):
        await fail_inside()

    [sbx] = entered
    assert (await sbx._container_state()).exists is False


@pytest.mark.usefixtures("selfhost_local_code_mode")
async def test_an_ephemeral_container_ends_itself_when_its_lifetime_runs_out() -> None:
    sandbox = local_sandbox.EphemeralDockerSandbox(_uid(), lifetime_seconds=2)
    await sandbox.ensure_started()

    async def gone() -> bool:
        return not (await sandbox._container_state()).exists

    await until(gone, "the container ending itself", within=30)


# --------------------------------------------------------------------------
# a temporary chat with memories off
# --------------------------------------------------------------------------


async def test_the_memoryless_container_shares_the_users_files_but_not_their_memories(
    sbx: LocalDockerSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The volume is not visible from the host, so the covered folders are made from inside it.
    monkeypatch.setattr(MemorylessDockerSandbox, "_make_covered_dirs", lambda self: None)
    await sbx.commands.run(
        "mkdir memory gaia-tasks && echo secret > memory/user.md && echo mine > note.txt"
        " && ln -s /workspace/memory link",
        cwd="/workspace",
    )
    blind = MemorylessDockerSandbox(sbx.user_id)
    try:
        await blind.ensure_started()
        seen = await blind.commands.run(
            "cat note.txt; ls -A memory gaia-tasks link/; touch memory/x 2>&1 || true",
            cwd="/workspace",
        )
    finally:
        await blind.kill()

    assert seen.stdout.startswith("mine\n")
    assert "user.md" not in seen.stdout
    assert "touch: cannot touch" in seen.stdout
    kept = await sbx.commands.run("cat memory/user.md", cwd="/workspace")
    assert kept.stdout == "secret\n"


async def _in_e2b_like_container(script: str) -> str:
    """Run a script as root in a container that, like an E2B sandbox, may make mount namespaces."""
    await ensure_local_sandbox_image()
    proc = await asyncio.create_subprocess_exec(
        *("docker", "run", "--rm", "--privileged", "--entrypoint", "bash", LOCAL_SANDBOX_IMAGE),
        *("-c", f"useradd user && {script}"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await proc.communicate()
    return stdout.decode()


async def test_a_hidden_command_sees_no_memories_and_everyone_else_still_does() -> None:
    files = (
        "mkdir -p /workspace/memory /workspace/s /mnt/jfs/memory && cd /workspace/s"
        " && echo secret | tee ../memory/user.md > /mnt/jfs/memory/user.md && ln -s ../memory link"
        " && chown -R user /workspace"
    )
    probe = hide_memories("id -un; pwd; ls -A ../memory link/ /mnt/jfs; echo out > made; exit 3")
    out = await _in_e2b_like_container(
        f"{files}; ({probe}); echo exit=$?; cat made ../memory/user.md; "
        f"cd /workspace/memory; ({hide_memories('ls -A; echo end')})"
    )
    assert out.splitlines() == [
        *("user", "/workspace/s", "../memory:", "", "/mnt/jfs:", "", "link/:"),
        *("exit=3", "out", "secret", "end"),
    ]


async def test_a_command_whose_memories_cannot_be_hidden_does_not_run() -> None:
    out = await _in_e2b_like_container(
        f"mkdir -p /workspace && touch /workspace/memory; ({hide_memories('echo ran')}); echo exit=$?"
    )
    assert "ran" not in out.splitlines()
    assert out.splitlines()[-1] == "exit=1"


async def test_a_hidden_command_cannot_read_them_through_another_chats_command() -> None:
    peek = "cat /proc/[0-9]*/root/workspace/memory/user.md 2>/dev/null; echo peeked"
    out = await _in_e2b_like_container(
        "mkdir -p /workspace/memory && echo secret > /workspace/memory/user.md"
        " && chown -R user /workspace && cd /workspace && setpriv --reuid=user --regid=user"
        " --init-groups sleep 60 & sleep 1; cd /workspace;"
        f" setpriv --reuid=user --regid=user --init-groups bash -c '{peek}' | sort -u;"
        f" ({hide_memories(peek)})"
    )
    # An ordinary command can, so the peek itself works.
    assert out.splitlines() == ["peeked", "secret", "peeked"]


async def test_a_hidden_command_holds_no_right_to_uncover_them() -> None:
    script = (
        "grep -cE '^Cap(Inh|Prm|Eff|Amb):.*[1-9a-f]' /proc/self/status;"
        " umount /workspace/memory 2>/dev/null || echo refused;"
        " unshare -Urm sh -c 'umount /workspace/memory; ls -A /workspace/memory' 2>/dev/null; echo end"
    )
    out = await _in_e2b_like_container(
        "mkdir -p /workspace/memory && echo secret > /workspace/memory/user.md"
        f" && chown -R user /workspace; ({hide_memories(script)})"
    )
    assert out.splitlines() == ["0", "refused", "end"]
