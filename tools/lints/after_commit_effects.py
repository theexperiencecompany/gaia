"""An after_commit step may only do what is safe to lose: a cache refresh, a hint, an analytics capture.

UnitOfWork.after_commit holds its steps in memory and runs them once after the commit, so a
crash between the commit and the step, or a step that raises, loses it for good. A job
enqueue, an email, a billing call or a workflow write the commit owes must survive that, so
it is an outbox row written inside the unit instead (app/services/outbox/), which a worker
retries until it lands. The rule follows every function an after_commit callback reaches
through apps/api/app, read whole from disk, so a run over a few staged files still sees it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from _call_index import CallIndex, Function, Module
from _common import Violation, app_relative, nodes_of, walk
from unit_required import ENQUEUE_METHODS, REPOSITORIES, _app_root, repository_writes

RULE = "after-commit-effects"
WHY = "an after_commit step runs once from memory, so a crash or a raise loses the job, email, billing call or workflow write it carried"
DOC = "tools/lints/README.md#after-commit-effects"

AFTER_COMMIT = "after_commit"
ENQUEUE_FUNCTIONS = frozenset({"app.workers.queue.enqueue_worker_job"})
EMAIL_FUNCTIONS = frozenset(
    {"app.services.email.service.send_email", "app.services.mail.mail_service.send_email"}
)
#: The billing SDK's package; a method of a class in a module that imports it and calls self.client is a billing call.
BILLING_PACKAGE = "dodopayments"
BILLING_CLIENT = "client"
WORKFLOW_REPOSITORIES = "app.db.repositories.workflow"


@dataclass
class _Reach:
    """What each app function reaches that must not ride on after_commit, as a call chain."""

    index: CallIndex
    writes: dict[str, frozenset[str]]
    found: dict[str, list[str] | None] = field(default_factory=dict)

    def function(self, function: Function) -> list[str] | None:
        if function.key in self.found:
            return self.found[function.key]
        self.found[function.key] = None
        module = self.index.modules[function.module]
        hit = self.body(function.node, module, function)
        self.found[function.key] = None if hit is None else [function.qualname, *hit]
        return self.found[function.key]

    def body(self, node: ast.AST, module: Module, scope: Function | None) -> list[str] | None:
        """Walk node and return the first chain to a forbidden effect, following every app function it names."""
        bills = any(source.split(".")[0] == BILLING_PACKAGE for source in module.imports.values())
        for child in walk(node):
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in ENQUEUE_METHODS
            ):
                return [f"{child.func.attr}() enqueues a job"]
            if bills and _is_self_client(child):
                return ["the billing client"]
            if isinstance(child, ast.Name | ast.Attribute) and isinstance(child.ctx, ast.Load):
                hit = self.reference(child, module, scope)
                if hit is not None:
                    return hit
        return None

    def reference(
        self, node: ast.Name | ast.Attribute, module: Module, scope: Function | None
    ) -> list[str] | None:
        chain = _chain(node)
        if chain is None:
            return None
        root, attrs = chain
        if root == "self" and scope is not None and scope.cls is not None and len(attrs) == 1:
            method = self.index.method(f"{module.name}.{scope.cls}", attrs[0])
            return self.function(method) if method is not None else None
        nested = _nested(scope, root)
        if nested is not None:
            return self.function(nested) if not attrs else None
        dotted = self.index.name_in(module, root)
        if dotted is None:
            return None
        return self.dotted(dotted, attrs)

    def dotted(self, dotted: str, attrs: list[str]) -> list[str] | None:
        for position, attr in enumerate(attrs):
            if dotted in self.index.modules:
                dotted = self.index.symbol(f"{dotted}.{attr}")
                continue
            if attr in self.writes.get(dotted, frozenset()) and dotted.startswith(
                WORKFLOW_REPOSITORIES
            ):
                return [f"{dotted.rpartition('.')[2]}.{attr}() writes workflow state"]
            cls = self.index.instance_class(dotted)
            method = self.index.method(cls, attr) if cls is not None else None
            if method is None or position != len(attrs) - 1:
                return None
            return self.function(method)
        return self.target(dotted)

    def target(self, dotted: str) -> list[str] | None:
        name = dotted.rpartition(".")[2]
        if dotted in ENQUEUE_FUNCTIONS:
            return [f"{name}() enqueues a job"]
        if dotted in EMAIL_FUNCTIONS:
            return [f"{name}() sends email"]
        if dotted.split(".")[0] == BILLING_PACKAGE:
            return [f"{dotted} is the billing SDK"]
        found = self.index.split(dotted)
        function = found[0].functions.get(found[1]) if found is not None else None
        return self.function(function) if function is not None else None


def _chain(node: ast.expr) -> tuple[str, list[str]] | None:
    attrs: list[str] = []
    while isinstance(node, ast.Attribute):
        attrs.insert(0, node.attr)
        node = node.value
    return (node.id, attrs) if isinstance(node, ast.Name) else None


def _is_self_client(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == BILLING_CLIENT
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def _nested(scope: Function | None, name: str) -> Function | None:
    while scope is not None:
        if name in scope.nested:
            return scope.nested[name]
        scope = scope.parent
    return None


def _callbacks(function: Function) -> list[ast.Call]:
    """Return the after_commit calls in function's own body, not in the functions nested in it."""
    out: list[ast.Call] = []
    stack: list[ast.AST] = list(function.node.body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == AFTER_COMMIT
            and node.args
        ):
            out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


def check(files: list[Path]) -> list[Violation]:
    """Flag every after_commit callback that reaches a job enqueue, an email, billing or a workflow write."""
    app_root = _app_root(files)
    if app_root is None or not (app_root / REPOSITORIES).is_dir():
        return []
    wanted = {path.resolve() for path in files if app_relative(path)}
    if not wanted:
        return []
    index = CallIndex.read(app_root)
    reach = _Reach(index, repository_writes(index))
    scanned = {
        name
        for name, module in index.modules.items()
        if any(node.attr == AFTER_COMMIT for node in nodes_of(module.tree, ast.Attribute))
        and module.path.resolve() in wanted
    }
    violations: list[Violation] = []
    for function in index.functions():
        if function.module not in scanned:
            continue
        module = index.modules[function.module]
        for call in _callbacks(function):
            hit = reach.body(call.args[0], module, function)
            if hit is None:
                continue
            violations.append(
                Violation(
                    path=module.path,
                    line=call.lineno,
                    detail=f"{function.qualname}() hands after_commit a step that reaches {' -> '.join(hit)}",
                    fix="write an outbox row inside the unit (app/services/outbox/) and run the effect from its handler",
                )
            )
    return violations
