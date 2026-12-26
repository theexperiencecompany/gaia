"""A tool that fails in plain words says "Error: " first: the run it was the last action of ends as done otherwise."""

import ast
from pathlib import Path
import re

import pytest

import app.agents.tools as tools_package

_TOOLS = Path(tools_package.__path__[0])
#: How a tool words that it did nothing. A result may still say so after its "Error: ".
_FAILURE = re.compile(
    r"(could not|couldn't|failed to|unable to|not (created|saved|done|run|sent|fully)\b"
    r"|the [^.]{0,30}could not be)",
    re.IGNORECASE,
)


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
    return ""


@pytest.mark.parametrize("path", sorted(_TOOLS.rglob("*.py")), ids=lambda path: path.stem)
def test_a_failure_told_in_words_opens_with_error(path: Path) -> None:
    returned = [
        (node.lineno, _opening(node.value))
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Return)
    ]
    assert [(line, text) for line, text in returned if _FAILURE.match(text)] == []
