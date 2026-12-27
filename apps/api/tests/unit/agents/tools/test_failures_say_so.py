"""A tool that fails in plain words says "Error: " first: the run it was the last action of ends as done otherwise."""

import ast
from pathlib import Path
import re

import pytest

from app.agents.core.subagents.call_record import _ERROR_TEXT
import app.agents.tools as tools_package

_TOOLS = Path(tools_package.__path__[0])
#: How a tool words that it did nothing. A result may still say so after its "Error: ".
_FAILURE = re.compile(
    r"(could not|couldn't|failed to|unable to|not (created|saved|done|run|sent|fully)\b"
    r"|the [^.]{0,30}could not be)",
    re.IGNORECASE,
)
#: Plain-word "Error ..." openings that do not match call_record._ERROR_TEXT (e.g. "Error reading file").
_PLAIN_ERROR_PREFIX = re.compile(r"^\s*Error\b")


def _opening(value: ast.expr | None) -> str:
    """Return the text a returned string opens with, a blank standing for each value put in it."""
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    if isinstance(value, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "_" for part in value.values
        )
    if isinstance(value, ast.BinOp):
        return _opening(value.left)
    if isinstance(value, ast.Tuple) and value.elts:
        return _opening(value.elts[0])
    return ""


def _tool_message_openings(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = (
            node.func.id
            if isinstance(node.func, ast.Name)
            else node.func.attr
            if isinstance(node.func, ast.Attribute)
            else ""
        )
        if func_name != "ToolMessage":
            continue
        content_expr = next((kw.value for kw in node.keywords if kw.arg == "content"), None)
        if content_expr is None and node.args:
            content_expr = node.args[0]
        found.append((node.lineno, _opening(content_expr)))
    return found


@pytest.mark.parametrize("path", sorted(_TOOLS.rglob("*.py")), ids=lambda path: path.stem)
def test_a_failure_told_in_words_opens_with_error(path: Path) -> None:
    tree = ast.parse(path.read_text())
    returned = [
        (node.lineno, _opening(node.value))
        for node in ast.walk(tree)
        if isinstance(node, ast.Return)
    ]
    candidates = [*returned, *_tool_message_openings(tree)]
    bad_failure_wording = [(line, text) for line, text in candidates if _FAILURE.match(text)]
    bad_error_prefix = [
        (line, text)
        for line, text in candidates
        if _PLAIN_ERROR_PREFIX.match(text) and _ERROR_TEXT.match(text) is None
    ]
    assert bad_failure_wording == []
    assert bad_error_prefix == []
