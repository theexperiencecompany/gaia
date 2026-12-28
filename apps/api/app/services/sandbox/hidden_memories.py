"""Run a command that cannot see what GAIA remembers of the user: the memory and tracked-todo folders.

The user's chats share one E2B sandbox, so the folders are hidden from the command alone: it runs
in a mount namespace of its own with an empty read-only folder over each. Its own user namespace
keeps it from reading them through /proc/<pid>/root of another chat's command. A self-host container
cannot make one, so there the chat gets MemorylessDockerSandbox instead.
"""

import shlex

from app.agents.workspace.paths import REMEMBERED_DIRNAMES, WORKSPACE_ROOT
from app.constants.sandbox import SANDBOX_JFS_MOUNT, SANDBOX_USER_HOME
from app.services.sandbox.local_sandbox import CodingSandbox, LocalDockerSandbox

_SANDBOX_USER = "user"
_HIDDEN_PATHS = (*(f"{WORKSPACE_ROOT}/{name}" for name in REMEMBERED_DIRNAMES), SANDBOX_JFS_MOUNT)


def hide_memories(script: str) -> str:
    """Wrap a script, to be run as root, so it runs as the sandbox user with the folders empty.

    Nothing of the script runs unless every folder that exists was hidden. The second cd leaves a
    working directory that was entered before the folders were covered. A Linux host may let only an
    administrator make a user namespace, so unshare still is one; entering it drops that for good.
    """
    as_user = shlex.join(
        [
            "setpriv",
            f"--reuid={_SANDBOX_USER}",
            f"--regid={_SANDBOX_USER}",
            "--init-groups",
            "--inh-caps=+sys_admin",
            "--ambient-caps=+sys_admin",
            "env",
            f"HOME={SANDBOX_USER_HOME}",
            f"USER={_SANDBOX_USER}",
            f"LOGNAME={_SANDBOX_USER}",
            "unshare",
            "--user",
            "--map-current-user",
            "bash",
            "-l",
            "-c",
            script,
        ]
    )
    covered = (
        f"for dir in {shlex.join(_HIDDEN_PATHS)}; do "
        '[ ! -e "$dir" ] || mount -t tmpfs -o ro,size=4k,mode=0555 tmpfs "$dir" || exit 1; '
        f'done; cd -- "$PWD" || exit 1; exec {as_user}'
    )
    return "exec " + shlex.join(
        ["unshare", "--mount", "--propagation", "private", "bash", "-c", covered]
    )


def without_memories(sbx: CodingSandbox, script: str) -> tuple[str, str | None]:
    """Return the script and the sandbox user to run it as so that it sees no memories.

    sbx is what acquire_sandbox yielded for hide_memories=True.
    """
    if isinstance(sbx, LocalDockerSandbox):
        return script, None
    return hide_memories(script), "root"
