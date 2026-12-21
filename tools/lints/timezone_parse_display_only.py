"""``Timezone.parse`` is called only where its result is rendered as text.

``Timezone.parse`` answers UTC, with a warning, for a zone it does not know, so a
label never fails to print. Anywhere else that fallback is a silent wrong answer:
a reminder stored with a mistyped zone came back as "UTC" and fired hours off, and
an offset out of range scheduled a todo in UTC without a word. A write or a
schedule calls ``Timezone.parse_strict`` (UTC for None, an unknown zone raises).

The mechanical line between the two: a function that returns ``str`` renders text,
so it may call ``parse``; every other function may not.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TypeGuard

from _common import Violation

RULE = "timezone-parse-display-only"
WHY = (
    "Timezone.parse turns an unknown zone into UTC, which only a rendered label can "
    "afford; a write or a schedule built on it runs hours off without an error"
)
DOC = "tools/lints/README.md#timezone-parse-display-only"


def _is_parse_call(node: ast.AST) -> TypeGuard[ast.Call]:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "parse"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "Timezone"
    )


def _returns_str(function: ast.FunctionDef | ast.AsyncFunctionDef | None) -> bool:
    returns = None if function is None else function.returns
    return isinstance(returns, ast.Name) and returns.id == "str"


def _calls_outside_text(tree: ast.AST) -> list[ast.Call]:
    found: list[ast.Call] = []

    def walk(node: ast.AST, enclosing: ast.FunctionDef | ast.AsyncFunctionDef | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                walk(child, child)
                continue
            if _is_parse_call(child) and not _returns_str(enclosing):
                found.append(child)
            walk(child, enclosing)

    walk(tree, None)
    return found


def check(files: list[Path]) -> list[Violation]:
    violations: list[Violation] = []
    for path in files:
        if "/app/" not in path.as_posix():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        violations.extend(
            Violation(
                path=path,
                line=call.lineno,
                detail="Timezone.parse outside a function that returns str",
                fix=(
                    "use Timezone.parse_strict(raw), which raises on an unknown zone; keep "
                    "Timezone.parse only in a function that renders the zone as text (-> str)"
                ),
            )
            for call in _calls_outside_text(tree)
        )
    return violations
