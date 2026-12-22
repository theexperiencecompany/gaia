"""The files a CI check reads that this change touched, through changes.sh's own contract."""

from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
#: changes.sh files' answer for "no scope: check everything".
FULL = "__FULL__"


def changed_for(task: str, *extensions: str) -> list[str] | None:
    """Return the changed repo paths nx matched to task, or None when everything must be checked.

    An empty answer is everything too: nx picked the task for a deletion or a file of another type.
    """
    answer = subprocess.run(
        ["bash", "scripts/ci/changes.sh", "files", "--task", task, *extensions],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    ).stdout.split()
    return None if FULL in answer or not answer else answer
