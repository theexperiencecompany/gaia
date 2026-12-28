"""How a command is kept from the memory folders in E2B; test_local_sandbox_docker.py runs it for real."""

import shlex
from unittest.mock import MagicMock

from app.services.sandbox.hidden_memories import hide_memories, without_memories
from app.services.sandbox.local_sandbox import MemorylessDockerSandbox


def test_the_folders_are_covered_by_root_before_the_script_runs_as_the_user_cut_off_from_other_chats() -> (
    None
):
    script = "echo 'a b' && ls memory"
    *namespace, covered = shlex.split(hide_memories(script))
    assert namespace == ["exec", "unshare", "--mount", "--propagation", "private", "bash", "-c"]

    cover, _, as_user = covered.rpartition("exec ")
    assert cover == (
        "for dir in /workspace/memory /workspace/gaia-tasks /mnt/jfs; do "
        '[ ! -e "$dir" ] || mount -t tmpfs -o ro,size=4k,mode=0555 tmpfs "$dir" || exit 1; '
        'done; cd -- "$PWD" || exit 1; '
    )
    assert shlex.split(as_user) == [
        *("setpriv", "--reuid=user", "--regid=user", "--init-groups"),
        *("--inh-caps=+sys_admin", "--ambient-caps=+sys_admin"),
        *("env", "HOME=/home/user", "USER=user", "LOGNAME=user"),
        *("unshare", "--user", "--map-current-user", "bash", "-l", "-c", script),
    ]


def test_only_an_e2b_sandbox_needs_the_script_wrapped_and_run_as_root() -> None:
    assert without_memories(MagicMock(), "ls") == (hide_memories("ls"), "root")
    assert without_memories(MemorylessDockerSandbox("u1"), "ls") == ("ls", None)
