"""The checks that already passed on this machine, so `mise ci:local` and the pre-push hook run each once.

CI's reuse-plan (verdict.py) skips a check when nothing it reads changed since its last pass;
this is the same rule for one machine. A pass is keyed by the merge-base, the environment
variables the targets declare and every changed file nx says the check reads, with its content,
so any edit that reaches the check runs it again. One that reads commits is keyed by HEAD too.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from lib import nx_affected

KEPT_SECONDS = 14 * 24 * 3600


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


@dataclass(frozen=True)
class Passes:
    root: Path
    # In the repository's shared git directory: every worktree reads the same passes.
    store: Path
    merge_base: str
    # Each task's key when the run began.
    keys: dict[str, str]
    reasons: nx_affected.Reasons

    @classmethod
    def of(cls, root: Path, base: str, reasons: nx_affected.Reasons) -> Passes:
        """Key each task nx reached; one it reached by more than changed files gets none."""
        store = (root / _git(root, "rev-parse", "--git-common-dir")).resolve() / "gaia-ci-local"
        merge_base = _git(root, "merge-base", base, "HEAD") if reasons else ""
        passes = cls(root, store, merge_base, {}, reasons)
        for task in reasons:
            key = passes._key(task)
            if key is not None:
                passes.keys[task] = key
        return passes

    def _key(self, task: str) -> str | None:
        check = nx_affected.checks().get(task)
        reasons = self.reasons[task]
        if check is None or not check.reuse or not all("file" in reason for reason in reasons):
            return None
        files = sorted({reason["file"] for reason in reasons})
        read = [(file, _digest(self.root / file)) for file in files]
        environment = [(name, os.environ.get(name)) for name in nx_affected.env_inputs()]
        head = _git(self.root, "rev-parse", "HEAD") if check.reads_commits else ""
        return hashlib.sha256(
            json.dumps([task, self.merge_base, environment, head, read]).encode()
        ).hexdigest()

    def recorded(self, task: str) -> bool:
        """Say whether the task passed on exactly these changes."""
        return task in self.keys and (self.store / self.keys[task]).is_file()

    def forget(self, task: str) -> None:
        """Drop the pass of a task about to run again: only this run's result may stand."""
        if task in self.keys:
            (self.store / self.keys[task]).unlink(missing_ok=True)

    def record(self, task: str) -> None:
        """Remember a pass, unless a file the check reads was edited while it ran."""
        key = self.keys.get(task)
        if key is None or self._key(task) != key:
            return
        self.store.mkdir(exist_ok=True)
        (self.store / key).touch()
        for old in self.store.iterdir():
            if time.time() - old.stat().st_mtime > KEPT_SECONDS:
                old.unlink(missing_ok=True)
