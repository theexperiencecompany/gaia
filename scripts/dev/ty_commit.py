#!/usr/bin/env python3
"""Type-check what a commit can break: its API files, and every file that imports one of them.

The whole API takes ty 1.4 GB and 27 s of CPU. A commit reaches a median 123 of its 3,900
files, which take 0.3 GB and 3 s. `mise ci:local` and CI still check the whole API.

Usage: ty_commit.py <staged .py file>...
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import cast

ROOT = Path(__file__).resolve().parents[2]
API = "apps/api"
TY = ("ty", "check", "--output-format", "concise", "--force-exclude")


def reached(staged: set[str], dependents: dict[str, list[str]]) -> list[str]:
    """Return the staged files and every file that imports one, sorted."""
    return sorted(staged.union(*(dependents.get(path, []) for path in staged)))


def _output(*command: str) -> str:
    return subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE, text=True, check=True).stdout


def main(argv: list[str]) -> None:
    """Replace this process with ty on the files the commit reaches."""
    if not argv:
        raise SystemExit("ty_commit.py: name the staged files (ty given none checks the whole repo)")
    staged = {Path(arg).resolve().relative_to(ROOT).as_posix() for arg in argv}
    if _output("git", "diff", "--cached", "--name-only", "--diff-filter=D", "--", f"{API}/*.py"):
        # The import graph no longer says who imported a deleted file.
        targets = [API]
    else:
        graph = _output("ruff", "analyze", "graph", "--preview", "--direction", "dependents", API)
        targets = reached(staged, cast("dict[str, list[str]]", json.loads(graph)))
    os.chdir(ROOT)
    os.execvp(TY[0], [*TY, *targets])


if __name__ == "__main__":
    main(sys.argv[1:])
