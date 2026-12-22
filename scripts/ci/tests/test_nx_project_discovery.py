"""Pin which directories nx searches for projects.

Agents keep scratch git worktrees under .context/ (Conductor's workspace
folder). Each one holds a full copy of every project.json, and nx reads only
.gitignore and .nxignore, not .git/info/exclude, so it found every project twice
and failed with "Failed to create project configurations", blamed on the last
plugin it loaded. Every ci:local lane then read red.
"""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRATCH_ROOT = REPO_ROOT / ".context" / "tmp"
SHARED_TS = Path("libs") / "shared" / "ts"


@pytest.fixture
def scratch_worktree() -> Iterator[Path]:
    """Return a scratch copy of a workspace package, as a worktree under .context/ would hold it."""
    root = SCRATCH_ROOT / f"nx-discovery-{uuid.uuid4().hex}"
    package = root / SHARED_TS
    package.mkdir(parents=True)
    for manifest in ("package.json", "project.json"):
        shutil.copy(REPO_ROOT / SHARED_TS / manifest, package / manifest)
    try:
        yield root
    finally:
        shutil.rmtree(root)


def test_a_worktree_under_the_agent_scratch_folder_adds_no_projects(
    scratch_worktree: Path, tmp_path: Path
) -> None:
    graph = tmp_path / "graph.json"
    shown = subprocess.run(
        ["pnpm", "exec", "nx", "graph", f"--file={graph}"],
        cwd=REPO_ROOT,
        env={**os.environ, "NX_NO_CLOUD": "true", "NX_DAEMON": "false"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert shown.returncode == 0, shown.stderr + shown.stdout
    nodes = json.loads(graph.read_text())["graph"]["nodes"].values()
    scratch = scratch_worktree.relative_to(REPO_ROOT).as_posix()
    assert [node["name"] for node in nodes if node["data"]["root"].startswith(scratch)] == []
