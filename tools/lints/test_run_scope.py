"""run.py given the changed files: the file-local rules read only those, every other rule still reads the app."""

import ast
from pathlib import Path

from _common import walk
import comment_slop
import dead_columns
import pytest
import run
import table_registry

CHANGED = Path("/repo/apps/api/app/changed.py")
UNCHANGED = Path("/repo/apps/api/app/unchanged.py")
TREE = [CHANGED, UNCHANGED]


def _scopes(monkeypatch: pytest.MonkeyPatch, handed: str | None) -> tuple[list[Path], list[Path]]:
    if handed is None:
        monkeypatch.delenv("CHANGED_FILES", raising=False)
    else:
        monkeypatch.setenv("CHANGED_FILES", handed)
    changed = run._changed_files()
    return run._scope(comment_slop, TREE, changed), run._scope(dead_columns, TREE, changed)


def test_a_file_local_rule_reads_the_changed_files_and_a_whole_app_rule_reads_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _scopes(monkeypatch, f"{CHANGED}\n") == ([CHANGED], TREE)


def test_a_change_that_only_deletes_files_still_runs_the_whole_app_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _scopes(monkeypatch, "") == ([], TREE)


@pytest.mark.parametrize("handed", [None, "__FULL__\n"])
def test_every_rule_reads_every_file_on_a_full_scan(
    monkeypatch: pytest.MonkeyPatch, handed: str | None
) -> None:
    assert _scopes(monkeypatch, handed) == (TREE, TREE)


def test_walk_yields_what_ast_walk_yields_and_again_from_its_kept_list() -> None:
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    expected = list(ast.walk(tree))
    assert list(walk(tree)) == expected
    assert list(walk(tree)) == expected


def test_an_edit_to_the_table_registry_judges_the_unchanged_table_modules() -> None:
    """Dropping a module from the registry fails that module's file, which did not change."""
    assert run._scope(table_registry, TREE, frozenset({CHANGED})) == TREE
