"""A function that makes more than one repository write makes them inside one unit_of_work.

Outside a unit every repository call commits on its own, so a function that writes twice can
die between the two and leave half an operation in the database: a todo retried but not
rescheduled, an account unlinked but its sessions kept. "async with unit_of_work()" makes the
writes land together or not at all (app/db/unit_of_work.py).

A repository write is a method of a class in app/db/repositories/ whose body builds an
INSERT, UPDATE or DELETE (or calls a method of its own class that does); the module-level
singletons (todo_repository = TodosRepository()) name the class a call reaches. The rule reads
the repositories from disk, so a run over a few staged files still knows every write.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import re
from typing import TypeGuard

from _common import Violation, app_relative

RULE = "unit-required"
WHY = "two repository writes outside a unit commit separately, so a crash between them leaves half an operation"
DOC = "tools/lints/README.md#unit-required"

REPOSITORIES = "db/repositories"
UNIT = "unit_of_work"
#: Functions whose writes are deliberately separate commits, each with the design that makes it safe.
PHASED: dict[str, str] = {
    "services/briefing/store.py::store_brief": (
        "the brief is stored before its link (whose target must exist) and stored again with "
        "its rendered edition; a render failure leaves it stored, undelivered, and rendered again"
    ),
    "services/tracked_todo_service.py::resume_paused_for": (
        "the un-pause commits before the run it queues can read it, so the queueing sits between "
        "the writes and no transaction spans it; a failed re-arm re-pauses the todo for the resume retry"
    ),
    "services/todos/todo_service.py::bulk_update_todos": (
        "the tracked and plain todos are separate groups whose writes set fields idempotently; "
        "the response reports each todo, and a retry finishes a half-applied bulk update"
    ),
}
_SQL_BUILDERS = frozenset({"insert", "update", "delete", "pg_insert"})
_WRITE_SQL = re.compile(r"\b(INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


def _builds_write(method: ast.AST) -> bool:
    for node in ast.walk(method):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in _SQL_BUILDERS:
            return True
        if isinstance(func, ast.Attribute) and func.attr.startswith("on_conflict_do"):
            return True
        if (
            isinstance(func, ast.Name)
            and func.id == "text"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and _WRITE_SQL.search(node.args[0].value)
        ):
            return True
    return False


def _self_calls(method: ast.AST) -> set[str]:
    return {
        node.func.attr
        for node in ast.walk(method)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "self"
    }


def _base_name(base: ast.expr) -> str | None:
    if isinstance(base, ast.Subscript):
        base = base.value
    return base.id if isinstance(base, ast.Name) else None


@dataclass
class _Repositories:
    """Each repository class's methods, and which singleton names which class."""

    bases: dict[str, list[str]]
    methods: dict[str, dict[str, ast.AST]]
    singletons: dict[str, str]

    def _all_methods(self, cls: str, seen: frozenset[str] = frozenset()) -> dict[str, ast.AST]:
        if cls not in self.methods or cls in seen:
            return {}
        out: dict[str, ast.AST] = {}
        for base in self.bases[cls]:
            out.update(self._all_methods(base, seen | {cls}))
        out.update(self.methods[cls])
        return out

    def writes_by_singleton(self) -> dict[str, frozenset[str]]:
        """Map each singleton to the public methods of its class that write."""
        out: dict[str, frozenset[str]] = {}
        for singleton, cls in self.singletons.items():
            methods = self._all_methods(cls)
            writes = {name for name, body in methods.items() if _builds_write(body)}
            grew = True
            while grew:
                grew = False
                for name, body in methods.items():
                    if name not in writes and _self_calls(body) & writes:
                        writes.add(name)
                        grew = True
            out[singleton] = frozenset(w for w in writes if not w.startswith("_"))
        return out


def _app_root(files: list[Path]) -> Path | None:
    for path in files:
        rel = app_relative(path)
        if rel is not None and path.as_posix().endswith(rel):
            return Path(path.as_posix().removesuffix(rel))
    return None


def _read_repositories(app_root: Path) -> _Repositories:
    repos = _Repositories(bases={}, methods={}, singletons={})
    for path in sorted((app_root / REPOSITORIES).glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                repos.bases[node.name] = [b for b in map(_base_name, node.bases) if b]
                repos.methods[node.name] = {
                    m.name: m
                    for m in node.body
                    if isinstance(m, ast.FunctionDef | ast.AsyncFunctionDef)
                }
            value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
            targets = (
                node.targets
                if isinstance(node, ast.Assign)
                else [node.target]
                if isinstance(node, ast.AnnAssign)
                else []
            )
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                for target in targets:
                    if isinstance(target, ast.Name):
                        repos.singletons[target.id] = value.func.id
    repos.singletons = {s: c for s, c in repos.singletons.items() if c in repos.methods}
    return repos


def _opens_unit(node: ast.AST) -> bool:
    if not isinstance(node, ast.AsyncWith):
        return False
    for item in node.items:
        call = item.context_expr
        if isinstance(call, ast.Call):
            func = call.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name == UNIT:
                return True
    return False


def _is_write(node: ast.AST, writes: dict[str, frozenset[str]]) -> TypeGuard[ast.Call]:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.attr in writes.get(node.func.value.id, frozenset())
    )


@dataclass(frozen=True)
class _Paths:
    """The writes on the paths through a block: those that run on past it, and those that end in it."""

    through: list[ast.Call] | None  # None when every path returns or raises
    ended: list[ast.Call]

    def then(self, after: _Paths) -> _Paths:
        if self.through is None:
            return self
        ended = max(self.ended, self.through + after.ended, key=len)
        through = None if after.through is None else self.through + after.through
        return _Paths(through, ended)

    def most(self) -> list[ast.Call]:
        return max(self.through or [], self.ended, key=len)


def _either(*arms: _Paths) -> _Paths:
    open_arms = [arm.through for arm in arms if arm.through is not None]
    through = max(open_arms, key=len) if open_arms else None
    return _Paths(through, max((arm.ended for arm in arms), key=len, default=[]))


def _expression_writes(node: ast.AST, writes: dict[str, frozenset[str]]) -> list[ast.Call]:
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
        return []
    found: list[ast.Call] = [node] if _is_write(node, writes) else []
    for child in ast.iter_child_nodes(node):
        found += _expression_writes(child, writes)
    return found


def _block(statements: list[ast.stmt], writes: dict[str, frozenset[str]]) -> _Paths:
    paths = _Paths([], [])
    for statement in statements:
        paths = paths.then(_statement(statement, writes))
    return paths


def _loop(node: ast.For | ast.AsyncFor | ast.While, writes: dict[str, frozenset[str]]) -> _Paths:
    head = node.iter if isinstance(node, ast.For | ast.AsyncFor) else node.test
    body = _block(node.body, writes)
    once = _either(_Paths([], []), _Paths(body.most(), body.ended))
    return _Paths(_expression_writes(head, writes), []).then(once).then(_block(node.orelse, writes))


def _try(node: ast.Try | ast.TryStar, writes: dict[str, frozenset[str]]) -> _Paths:
    body = _block(node.body, writes)
    handlers = [_Paths(body.most(), []).then(_block(h.body, writes)) for h in node.handlers]
    main = _either(body.then(_block(node.orelse, writes)), *handlers)
    return main.then(_block(node.finalbody, writes))


def _statement(node: ast.stmt, writes: dict[str, frozenset[str]]) -> _Paths:
    """Return the writes one pass through a statement makes outside a unit.

    Only one arm of an if or a match runs. A loop counts one iteration: each item's writes are
    its own operation, and a sweep held in one transaction would lock every row until the last.
    """
    if _opens_unit(node) or isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        paths = _Paths([], [])
    elif isinstance(node, ast.Return | ast.Raise | ast.Continue | ast.Break):
        paths = _Paths(None, _expression_writes(node, writes))
    elif isinstance(node, ast.If):
        arms = _either(_block(node.body, writes), _block(node.orelse, writes))
        paths = _Paths(_expression_writes(node.test, writes), []).then(arms)
    elif isinstance(node, ast.Match):
        arms = _either(*(_block(case.body, writes) for case in node.cases))
        paths = _Paths(_expression_writes(node.subject, writes), []).then(arms)
    elif isinstance(node, ast.For | ast.AsyncFor | ast.While):
        paths = _loop(node, writes)
    elif isinstance(node, ast.Try | ast.TryStar):
        paths = _try(node, writes)
    elif isinstance(node, ast.With | ast.AsyncWith):
        items = [w for item in node.items for w in _expression_writes(item.context_expr, writes)]
        paths = _Paths(items, []).then(_block(node.body, writes))
    else:
        paths = _Paths(_expression_writes(node, writes), [])
    return paths


def check(files: list[Path]) -> list[Violation]:
    """Flag every function outside the repositories that makes two or more writes outside a unit."""
    app_root = _app_root(files)
    if app_root is None or not (app_root / REPOSITORIES).is_dir():
        return []
    writes = _read_repositories(app_root).writes_by_singleton()
    violations: list[Violation] = []
    for path in files:
        rel = app_relative(path)
        if rel is None or rel.startswith("db/"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if f"{rel}::{node.name}" in PHASED:
                continue
            calls = _block(node.body, writes).most()
            if len(calls) >= 2:
                named = ", ".join(sorted({ast.unparse(call.func) for call in calls}))
                violations.append(
                    Violation(
                        path=path,
                        line=calls[0].lineno,
                        detail=f"{node.name}() makes {len(calls)} repository writes outside a unit ({named})",
                        fix='wrap the writes in "async with unit_of_work():" so they commit together',
                    )
                )
    return violations
