"""No test sleeps: a sleep is a guess at how long the machine takes, and a loaded one takes longer.

tests/_harness/waits.py is the one file that may, and says what to use instead. sleep(0) only gives
the loop a turn, so it stays.
"""

import ast
from collections.abc import Iterator
from pathlib import Path
import re
from typing import TypeGuard

import pytest

TESTS = Path(__file__).resolve().parents[1]
WAITS = TESTS / "_harness" / "waits.py"
SLEEPS = frozenset({"asyncio.sleep", "asyncio.tasks.sleep", "time.sleep", "anyio.sleep"})
OUTLAST = "tests._harness.waits.outlast"


def _imported(tree: ast.AST) -> dict[str, str]:
    """Return what each name the file imports or assigns stands for: {"t": "time", "nap": "time.sleep"}."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=aliases):
                for alias in aliases:
                    names[alias.asname or alias.name.split(".")[0]] = (
                        alias.name if alias.asname else alias.name.split(".")[0]
                    )
            case ast.ImportFrom(module=str(module), names=aliases, level=0):
                names |= {alias.asname or alias.name: f"{module}.{alias.name}" for alias in aliases}
    return names


def _meaning(node: ast.expr, names: dict[str, str]) -> str:
    """Return the dotted name node stands for, imports resolved; empty when it is not one."""
    match node:
        case ast.Name(id=name):
            return names.get(name, name)
        case ast.Attribute(value=value, attr=attr) if owner := _meaning(value, names):
            return f"{owner}.{attr}"
        case _:
            return ""


def _is_name(node: ast.AST) -> TypeGuard[ast.expr]:
    return isinstance(node, ast.Name | ast.Attribute)


def fixed_sleeps(source: str) -> Iterator[tuple[int, str]]:
    """Yield the line and the problem of every sleep in source, called or handed on under any name."""
    tree = ast.parse(source)
    names = _imported(tree)
    turns = {
        id(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and [ast.unparse(arg) for arg in node.args] == ["0"]
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            # Imported by name, a sleep reaches every file that imports this one, under any name.
            for alias in node.names:
                if f"{node.module}.{alias.name}" in SLEEPS:
                    yield node.lineno, f"{node.module}.{alias.name}: import the module instead"
        if not isinstance(node, ast.expr):
            continue
        meaning = _meaning(node, names)
        if meaning.endswith(tuple(SLEEPS)) and id(node) not in turns:
            yield node.lineno, f"{meaning}: wait with tests/_harness/waits.py"
        if isinstance(node, ast.Call) and _meaning(node.func, names) == OUTLAST:
            limits = [_meaning(p, names) for a in node.args for p in ast.walk(a) if _is_name(p)]
            if not any(limit.startswith("app.") for limit in limits):
                yield node.lineno, "outlast: name the product's own limit, imported from app"


def test_no_test_sleeps() -> None:
    offenders = [
        f"{path.relative_to(TESTS)}:{line}: {problem}"
        for path in sorted(TESTS.rglob("*.py"))
        if path != WAITS
        # Reading each file costs little, parsing all of them 20 s on a loaded machine.
        if re.search(r"\b(sleep|outlast)\b", source := path.read_text())
        for line, problem in fixed_sleeps(source)
    ]
    assert not offenders, "\n".join(offenders)


@pytest.mark.parametrize(
    "source",
    [
        "import asyncio\nasyncio.sleep(0.1)",
        "import time\ntime.sleep(SECONDS)",
        "import anyio\nanyio.sleep(5)",
        "from asyncio import sleep\nsleep(0.1)",
        "from time import sleep as nap\nnap(0.1)",
        "import time as t\nt.sleep(1)",
        "import asyncio as aio\naio.sleep(delay=1)",
        "import asyncio\nwait_a_bit = asyncio.sleep",
        "import asyncio\nclient.get = AsyncMock(side_effect=asyncio.sleep)",
        "import asyncio\nfrom functools import partial\npause = partial(asyncio.sleep, 0.1)",
        "import asyncio\nasync def settle():\n    await asyncio.sleep(0.1)",
        "from asyncio import sleep as nap",
        "from tests.helpers import asyncio\nasyncio.sleep(0.1)",
        "from tests._harness.waits import outlast\noutlast(60, of='the host')",
        "from tests._harness.waits import outlast\nLONG = 60\noutlast(LONG, of='the host')",
    ],
)
def test_each_way_to_sleep_is_caught(source: str) -> None:
    assert list(fixed_sleeps(source))


@pytest.mark.parametrize(
    "source",
    [
        "import asyncio\nasyncio.sleep(0)",
        "from app.constants.browser import LEASE\n"
        "from tests._harness.waits import outlast\noutlast(LEASE * 2, of='Redis')",
        "patch('app.db.redis.asyncio.sleep', AsyncMock())",
    ],
)
def test_a_turn_of_the_loop_and_a_named_limit_are_allowed(source: str) -> None:
    assert not list(fixed_sleeps(source))
