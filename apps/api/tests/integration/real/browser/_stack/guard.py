"""Run one stack process so it dies with the test process that started it, engines and all.

Run as python -m tests.integration.real.browser._stack.guard <parent pid> <argv...>.
The guard leads its own process group (the stack starts it in a new session),
asks the kernel to tell it when its parent dies (PR_SET_PDEATHSIG on Linux, a
kqueue NOTE_EXIT watch on macOS), and runs argv as its child in the same group. When the test process is killed hard,
the signal arrives and the guard SIGKILLs the whole group: the child and every
engine the child started. A normal stop's SIGTERM reaches the child itself, and
the guard waits for it and exits with its code.
"""

from __future__ import annotations

import ctypes
import os
import select
import signal
import subprocess  # nosec B404 -- runs the stack's own fixed argv, never a shell
import sys
import threading
from types import FrameType

#: prctl's option for the signal a process receives when its parent dies.
_PR_SET_PDEATHSIG = 1
#: The parent-death signal: not SIGTERM, which a normal stop sends to the whole group.
_PARENT_DIED = signal.SIGUSR1


def _kill_the_group(_signum: int, _frame: FrameType | None) -> None:
    os.killpg(0, signal.SIGKILL)


def _die_with(parent_pid: int) -> None:
    """Have the kernel tell this process when its parent dies; a parent already gone kills the group now."""
    if sys.platform.startswith("linux"):
        signal.signal(_PARENT_DIED, _kill_the_group)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_PDEATHSIG, _PARENT_DIED, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) failed")
    elif sys.platform == "darwin":
        _watch_on_kqueue(parent_pid)
    else:
        raise RuntimeError(
            f"the browser stack ties its processes to the test process on Linux and macOS, not {sys.platform}"
        )
    # The parent may have died before the watch took effect; then nothing will ever tell.
    if os.getppid() != parent_pid:
        _kill_the_group(_PARENT_DIED, None)


# Defined only on macOS: Linux has no kqueue, and the platform check lets mypy skip it there.
if sys.platform == "darwin":

    def _watch_on_kqueue(parent_pid: int) -> None:
        """Kill the group from a watcher thread the moment the parent exits (macOS has no PDEATHSIG)."""
        queue = select.kqueue()
        watch = select.kevent(
            parent_pid,
            filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD,
            fflags=select.KQ_NOTE_EXIT,
        )
        queue.control([watch], 0)

        def wait_for_exit() -> None:
            queue.control(None, 1)
            _kill_the_group(_PARENT_DIED, None)

        threading.Thread(target=wait_for_exit, name="parent-exit", daemon=True).start()


def main() -> None:
    parent_pid, argv = int(sys.argv[1]), sys.argv[2:]
    _die_with(parent_pid)
    child = subprocess.Popen(argv)  # nosec B603 -- the stack's fixed argv
    # Ignored only after the spawn, which would inherit it: a stop's SIGTERM is the
    # child's to act on, and the guard outlives it to report the child's exit.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    sys.exit(child.wait())


if __name__ == "__main__":
    main()
