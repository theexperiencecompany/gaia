"""Behaviour tests for tools/lints/check_ignore_whys.py.

The checker replaces the set-ratchet: every escape hatch in the root
``pyproject.toml`` (ruff ``ignore``, ruff ``per-file-ignores``, a ty rule below
error, ty's ``exclude``) must carry a why-comment — trailing, or in a comment block
directly above. Strict adjacency: a distant
comment must not silently cover a newly appended entry.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

_HERE = Path(__file__).resolve().parent
SCRIPT = _HERE / "check_ignore_whys.py"
COMMON = _HERE / "_common.py"

MINIMAL = """\
[tool.ruff.lint]
ignore = [
  "E741",  # ambiguous single-letter name is out of style scope
]

[tool.ruff.lint.per-file-ignores]
"apps/x/handlers.py" = ["ARG001"]  # DI binds by name; unused params are contract

[tool.ty.src]
# Runs in another toolchain, whose packages this environment lacks.
exclude = ["apps/x/templates/"]

[tool.ty.rules]
all = "error"
truthiness = "ignore"  # bans a habit the code relies on
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    lints_dir = tmp_path / "tools" / "lints"
    lints_dir.mkdir(parents=True)
    shutil.copy(SCRIPT, lints_dir / "check_ignore_whys.py")
    shutil.copy(COMMON, lints_dir / "_common.py")
    (tmp_path / "pyproject.toml").write_text(MINIMAL)
    return tmp_path


def run(repo: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["python3", "tools/lints/check_ignore_whys.py"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def test_all_documented_passes(repo: Path) -> None:
    result = run(repo)
    assert result.returncode == 0, result.stderr
    assert "OK" in result.stdout


def test_undocumented_global_ignore_fails(repo: Path) -> None:
    text = MINIMAL.replace(
        '  "E741",  # ambiguous single-letter name is out of style scope',
        '  "E741",  # ambiguous single-letter name is out of style scope\n  "B007",',
    )
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 1
    assert 'ignore["B007"] has no why-comment' in result.stderr


def test_trailing_comment_stripped_from_global_ignore_fails(repo: Path) -> None:
    text = MINIMAL.replace(
        '  "E741",  # ambiguous single-letter name is out of style scope',
        '  "E741",',
    )
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 1
    assert 'ignore["E741"] has no why-comment' in result.stderr


def test_undocumented_per_file_entry_fails(repo: Path) -> None:
    text = MINIMAL.replace(
        "[tool.ruff.lint.per-file-ignores]\n",
        '[tool.ruff.lint.per-file-ignores]\n"apps/y/routes.py" = ["ARG002"]\n',
    )
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 1
    assert '"apps/y/routes.py"' in result.stderr


def test_distant_group_comment_does_not_cover_new_entry(repo: Path) -> None:
    """Strict adjacency: a comment above sibling A must not justify appended B."""
    text = MINIMAL.replace(
        '  "E741",  # ambiguous single-letter name is out of style scope',
        '  "E741",\n  "B007",  # unused loop variable renames are noisy churn',
    )
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 1
    assert 'ignore["E741"] has no why-comment' in result.stderr


@pytest.mark.parametrize("level", ["ignore", "warn"])
@pytest.mark.parametrize(
    "header",
    ["", '\n[[tool.ty.overrides]]\ninclude = ["**/tests/**"]\n[tool.ty.overrides.rules]\n'],
)
def test_a_lowered_ty_rule_without_a_why_fails(repo: Path, header: str, level: str) -> None:
    (repo / "pyproject.toml").write_text(f'{MINIMAL}{header}unsound-return = "{level}"\n')
    result = run(repo)
    assert result.returncode == 1
    assert "ty-rule[unsound-return] has no why-comment" in result.stderr


def test_a_ty_rule_held_at_error_is_not_an_escape_hatch(repo: Path) -> None:
    (repo / "pyproject.toml").write_text(MINIMAL + 'unsound-return = "error"\n')
    result = run(repo)
    assert result.returncode == 0, result.stderr


def test_files_ty_skips_need_a_why(repo: Path) -> None:
    text = MINIMAL.replace(
        "# Runs in another toolchain, whose packages this environment lacks.\n", ""
    )
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 1
    assert "ty-exclude has no why-comment" in result.stderr


def test_a_multi_line_block_comment_counts(repo: Path) -> None:
    text = MINIMAL.replace("# Runs in another", "# Why these are skipped:\n# they run in another")
    (repo / "pyproject.toml").write_text(text)
    result = run(repo)
    assert result.returncode == 0, result.stderr
