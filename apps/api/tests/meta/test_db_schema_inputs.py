"""The nx dbSchema input names every file the five db-* gates import, so no edit can skip them."""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

API_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = API_ROOT.parents[1]
PROJECT_JSON = API_ROOT / "project.json"

# The gates' Python entry points: alembic's env.py and every revision, plus the two schema scripts.
ENTRY_SOURCES = (
    "app/db/migrations/env.py",
    "app/db/migrations/versions/*.py",
    "scripts/schema_db.py",
    "scripts/schema_parity.py",
)

# Runs in a fresh interpreter: the test process already holds the whole app in sys.modules.
CLOSURE_PROBE = """
import ast, glob, importlib, json, sys
from pathlib import Path

sys.path.insert(0, ".")
import tests.offline_env  # noqa: F401  (settings refuse to load without it)

roots = ("app", "shared", "tests")
modules = set()
for pattern in json.loads(sys.argv[1]):
    for path in glob.glob(pattern):
        for node in ast.walk(ast.parse(Path(path).read_text())):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            modules.update(n for n in names if n.split(".")[0] in roots)
for name in sorted(modules):
    importlib.import_module(name)

repo = Path(sys.argv[2])
files = set()
for module in list(sys.modules.values()):
    origin = getattr(module, "__file__", None)
    if not origin:
        continue
    try:
        relative = Path(origin).resolve().relative_to(repo)
    except ValueError:
        continue
    if relative.parts[0] in ("apps", "libs"):
        files.add(relative.as_posix())
print(json.dumps(sorted(files)))
"""


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate an nx glob (double star crosses directories, single star does not) into a regex."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + r"\Z")


def _db_schema_globs() -> list[str]:
    inputs = json.loads(PROJECT_JSON.read_text())["namedInputs"]["dbSchema"]
    globs = []
    for entry in inputs:
        if entry.startswith("{projectRoot}/"):
            globs.append("apps/api/" + entry.removeprefix("{projectRoot}/"))
        elif entry.startswith("{workspaceRoot}/"):
            globs.append(entry.removeprefix("{workspaceRoot}/"))
    return globs


def _imported_repo_files() -> list[str]:
    probe = subprocess.run(
        [
            sys.executable,
            "-P",
            "-c",
            CLOSURE_PROBE,
            json.dumps(list(ENTRY_SOURCES)),
            str(REPO_ROOT),
        ],
        cwd=API_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(probe.stdout)


def test_db_schema_input_covers_every_file_the_db_gates_import() -> None:
    """A service edit must not run the db gates, and a model import must not escape them silently."""
    patterns = [_glob_regex(g) for g in _db_schema_globs()]
    escaped = [f for f in _imported_repo_files() if not any(p.match(f) for p in patterns)]

    assert not escaped, "add these to dbSchema in apps/api/project.json:\n" + "\n".join(escaped)
