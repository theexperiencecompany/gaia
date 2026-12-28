"""cached_vulture reports what vulture reports, on a first run and on one that reads its cache."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parent / "cached_vulture.py"
CONFIG = (
    '[tool.vulture]\npaths = ["src"]\nignore_names = ["kept"]\nignore_decorators = ["@route"]\n'
)
MODULE = (
    "import os\n"
    "def used(): return 1\n"
    "def dead(arg):\n    return 2\n    print(arg)\n"
    "def kept(): pass\n"
    "@route\ndef handler(): pass\n"
    "class Dead:\n    @property\n    def size(self): self.width = 1\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "pyproject.toml").write_text(CONFIG)
    (root / "src" / "module.py").write_text(MODULE)
    (root / "src" / "caller.py").write_text("from module import used\nused()\n")
    return root


def _run(repo: Path, *command: str) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, *command],
        cwd=repo,
        env=dict(os.environ),
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def test_it_reports_what_vulture_does_with_and_without_a_cache(repo: Path) -> None:
    expected = _run(repo, "-m", "vulture")
    assert "unused function 'dead'" in expected[1]
    assert _run(repo, str(SCRIPT)) == expected
    assert _run(repo, str(SCRIPT)) == expected


@pytest.mark.parametrize(
    ("name", "text"),
    [
        pytest.param("src/caller.py", "", id="the-last-use-goes"),
        pytest.param("src/new.py", "def dead_too(): pass\n", id="a-new-file"),
        pytest.param("src/new.py", "def broken(:\n", id="a-file-that-does-not-parse"),
        pytest.param("pyproject.toml", CONFIG.replace("kept", "dead"), id="another-ignore-list"),
    ],
)
def test_an_edit_after_a_cached_run_is_seen(repo: Path, name: str, text: str) -> None:
    before = _run(repo, str(SCRIPT))
    (repo / name).write_text(text)
    expected = _run(repo, "-m", "vulture")
    assert expected != before
    assert _run(repo, str(SCRIPT)) == expected
    assert _run(repo, str(SCRIPT)) == expected
