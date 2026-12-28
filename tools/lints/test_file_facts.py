"""_file_facts: a fact is read back only for the same path, content, context and lint source."""

from pathlib import Path

import _file_facts
from _file_facts import Extraction, file_facts
import pytest


class _Reader:
    """An extraction that remembers which files it was made to read."""

    def __init__(self) -> None:
        self.read: list[str] = []

    def __call__(self, path: Path) -> list[str]:
        self.read.append(path.name)
        return path.read_text().split()


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "tree"
    root.mkdir()
    (root / "a.py").write_text("one two")
    (root / "b.py").write_text("three")
    return root


def _facts(root: Path, reader: _Reader, context: str = "") -> dict[str, list[str]]:
    found = file_facts(Extraction("words", reader, context), sorted(root.glob("*.py")), root)
    return {path.name: fact for path, fact in found.items()}


def test_an_unchanged_file_is_not_read_twice_and_an_edited_one_is(tree: Path) -> None:
    expected = {"a.py": ["one", "two"], "b.py": ["three"]}
    assert _facts(tree, _Reader()) == expected
    again = _Reader()
    assert _facts(tree, again) == expected
    assert again.read == []

    (tree / "b.py").write_text("four")
    edited = _Reader()
    assert _facts(tree, edited) == {**expected, "b.py": ["four"]}
    assert edited.read == ["b.py"]


def test_another_checkout_of_the_same_file_shares_its_fact(tree: Path, tmp_path: Path) -> None:
    _facts(tree, _Reader())
    other = tmp_path / "other"
    other.mkdir()
    (other / "a.py").write_text("one two")
    reader = _Reader()
    assert _facts(other, reader) == {"a.py": ["one", "two"]}
    assert reader.read == []


def test_the_same_text_at_another_path_is_its_own_file(tree: Path) -> None:
    _facts(tree, _Reader())
    (tree / "c.py").write_text("three")
    reader = _Reader()
    _facts(tree, reader)
    assert reader.read == ["c.py"]


def test_another_context_or_another_version_of_the_lints_reads_every_file(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _facts(tree, _Reader())
    other_context = _Reader()
    _facts(tree, other_context, context="more names")
    assert other_context.read == ["a.py", "b.py"]

    monkeypatch.setattr(_file_facts, "lint_version", lambda sources: f"edited-{sources.name}")
    edited_lints = _Reader()
    _facts(tree, edited_lints)
    assert edited_lints.read == ["a.py", "b.py"]


def test_the_version_follows_the_source_of_the_lints(tmp_path: Path) -> None:
    (tmp_path / "rule.py").write_text("LIMIT = 1\n")
    before = _file_facts.lint_version(tmp_path)
    (tmp_path / "rule.py").write_text("LIMIT = 2\n")
    _file_facts.lint_version.cache_clear()
    assert _file_facts.lint_version(tmp_path) != before


@pytest.mark.parametrize("left", ['{"half": ', "[]"])
def test_a_broken_cache_is_rebuilt(tree: Path, lint_cache: Path, left: str) -> None:
    _facts(tree, _Reader())
    [stored] = lint_cache.glob("words-*.json")
    stored.write_text(left)
    reader = _Reader()
    assert _facts(tree, reader) == {"a.py": ["one", "two"], "b.py": ["three"]}
    assert reader.read == ["a.py", "b.py"]


def test_a_failed_extraction_keeps_nothing(tree: Path, lint_cache: Path) -> None:
    def fail(path: Path) -> list[str]:
        raise SyntaxError(path.name)

    with pytest.raises(SyntaxError):
        file_facts(Extraction("words", fail), [tree / "a.py"], tree)
    assert not lint_cache.exists()


def test_a_file_saved_while_it_is_read_leaves_no_fact_under_its_old_content(tree: Path) -> None:
    """Undoing the save in any worktree would have read the other content's answer back."""
    before = (tree / "a.py").read_text()

    class _SavedMeanwhile(_Reader):
        def __call__(self, path: Path) -> list[str]:
            if path.name == "a.py":
                path.write_text("clean")
            return super().__call__(path)

    assert _facts(tree, _SavedMeanwhile())["a.py"] == ["clean"]
    (tree / "a.py").write_text(before)
    assert _facts(tree, _Reader())["a.py"] == before.split()
