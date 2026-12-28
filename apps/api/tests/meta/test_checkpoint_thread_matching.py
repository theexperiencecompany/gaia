"""No query matches part of a checkpoint thread id.

The rows carry no user id, so a pattern reaches other people's conversations. A query names whole
ids or a fixed start, from app/utils/checkpoint_threads.py.
"""

import ast
from pathlib import Path
import re

import pytest

APP = Path(__file__).resolve().parents[2] / "app"
_PATTERN_ON_THREAD_ID = re.compile(
    r"\bthread_id\b\"?(::\w+)?\s*(NOT\s+)?(I?LIKE\b|SIMILAR\s+TO\b|!?~)"
    r"|\b(position|strpos|regexp_\w+)\s*\([^)]*\bthread_id\b",
    re.IGNORECASE,
)


def _text(node: ast.AST) -> str:
    """Return the literal text of a string expression, pieces joined by + included; empty otherwise."""
    match node:
        case ast.Constant(value=str(value)):
            return value
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return _text(left) + _text(right)
        case _:
            return ""


def _patterns_on_thread_id(source: str) -> list[str]:
    texts = (_text(node) for node in ast.walk(ast.parse(source)))
    return [text.strip() for text in texts if _PATTERN_ON_THREAD_ID.search(text)]


def test_no_query_matches_part_of_a_thread_id() -> None:
    found = {
        str(path.relative_to(APP)): patterns
        for path in sorted(APP.rglob("*.py"))
        if "thread_id" in (source := path.read_text())
        if (patterns := _patterns_on_thread_id(source))
    }
    assert found == {}


@pytest.mark.parametrize(
    "query",
    [
        "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id LIKE ANY(%s)",
        "DELETE FROM checkpoints WHERE thread_id\n  ILIKE %s",
        "SELECT 1 FROM checkpoints WHERE thread_id ~ %s",
        "SELECT 1 FROM checkpoints WHERE strpos(thread_id, %s) > 0",
        'SELECT 1 FROM checkpoints WHERE "thread_id" LIKE ANY(%s)',
    ],
)
def test_the_check_sees_a_pattern(query: str) -> None:
    assert _patterns_on_thread_id(f"query = {query!r}") == [query]


def test_the_check_reads_a_query_built_from_pieces() -> None:
    assert _patterns_on_thread_id('query = "WHERE thread_id " + "LIKE ANY(%s)"')


def test_the_check_allows_whole_ids_and_a_fixed_start() -> None:
    assert not _patterns_on_thread_id(
        'query = "WHERE thread_id = ANY(%s) OR starts_with(thread_id, %s)"'
    )
