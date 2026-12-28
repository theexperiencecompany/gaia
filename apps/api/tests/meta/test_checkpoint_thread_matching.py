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
    r"\bthread_id\b(::\w+)?\s*(NOT\s+)?(I?LIKE\b|SIMILAR\s+TO\b|!?~)"
    r"|\b(position|strpos|regexp_\w+)\s*\([^)]*\bthread_id\b",
    re.IGNORECASE,
)


def _literals(source: str) -> list[str]:
    return [
        node.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def test_no_query_matches_part_of_a_thread_id() -> None:
    found = [
        f"{path.relative_to(APP)}: {literal.strip()}"
        for path in sorted(APP.rglob("*.py"))
        if "thread_id" in (source := path.read_text())
        for literal in _literals(source)
        if _PATTERN_ON_THREAD_ID.search(literal)
    ]
    assert found == []


@pytest.mark.parametrize(
    "query",
    [
        "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id LIKE ANY(%s)",
        "DELETE FROM checkpoints WHERE thread_id\n  ILIKE %s",
        "SELECT 1 FROM checkpoints WHERE thread_id ~ %s",
        "SELECT 1 FROM checkpoints WHERE strpos(thread_id, %s) > 0",
    ],
)
def test_the_check_sees_a_pattern(query: str) -> None:
    assert _PATTERN_ON_THREAD_ID.search(query)


def test_the_check_allows_whole_ids_and_a_fixed_start() -> None:
    assert not _PATTERN_ON_THREAD_ID.search(
        "WHERE thread_id = ANY(%s) OR starts_with(thread_id, %s)"
    )
