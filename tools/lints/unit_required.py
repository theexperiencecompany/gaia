"""Repository writes that one operation reaches with no slow call between them land in one unit_of_work.

Outside a unit every repository call commits on its own, so an operation that writes twice can
die between the two and leave half of it in the database: a todo retried but not rescheduled,
an account unlinked but its sessions kept. A @unit_of_work function makes its writes land
together or not at all (app/db/unit_of_work.py).

The rule follows calls through apps/api/app, so writes made by two helpers count as two. A slow
call (an LLM, an outside HTTP API, a sleep) between writes splits them: holding a transaction
open across it would pin a connection for seconds, so those steps stay separate commits and the
later ones must be safe to retry. A write is a public method of a class in app/db/repositories/
that builds an INSERT, UPDATE or DELETE (or calls a method of its own class that does); the rule
reads the whole app tree from disk, so a run over a few staged files still sees every path.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
import re

from _call_index import CallIndex, Function, Module
from _common import Violation, app_relative
from _write_paths import (
    EMPTY,
    SLOW,
    Choice,
    Effect,
    End,
    Loop,
    Node,
    Path as WritePath,
    Paths,
    Recovering,
    Seq,
    Try,
    Unit,
    label,
    run,
    single,
    union,
)

RULE = "unit-required"
WHY = "two repository writes outside a unit commit separately, so a crash between them leaves half an operation"
DOC = "tools/lints/README.md#unit-required"

REPOSITORIES = "db/repositories"
UNIT = "unit_of_work"
#: Third-party packages whose calls leave the process for an outside service or a model.
SLOW_PACKAGES = frozenset(
    {
        "aiohttp",
        "boto3",
        "botocore",
        "browser_use",
        "cdp_use",
        "cloudinary",
        "composio",
        "composio_client",
        "crawl4ai",
        "dodopayments",
        "e2b",
        "e2b_code_interpreter",
        "firecrawl",
        "google",
        "googleapiclient",
        "httpx",
        "langchain",
        "langchain_core",
        "langchain_google_genai",
        "langchain_openai",
        "langchain_openrouter",
        "livekit",
        "llama_cloud_services",
        "mcp",
        "mcp_use",
        "openai",
        "openrouter",
        "playwright",
        "requests",
        "resend",
        "slack_sdk",
        "tavily",
        "websockets",
        "workos",
    }
)
#: Calls that wait: a sleep, a bounded wait, a subprocess, a blocking stream read, or a model or graph run.
SLOW_CALLS = frozenset(
    {
        "asyncio.sleep",
        "asyncio.wait",
        "asyncio.wait_for",
        "asyncio.timeout",
        "asyncio.timeout_at",
        "asyncio.to_thread",
        "asyncio.create_subprocess_exec",
        "asyncio.create_subprocess_shell",
    }
)
SLOW_METHODS = frozenset({"ainvoke", "astream", "astream_events", "abatch", "agenerate", "wait"})
#: A job enqueue hands work to a worker outside the transaction, so it cannot roll back with it.
ENQUEUE_METHODS = frozenset({"enqueue_job"})
#: Functions that hand data to readers in other processes, so what they announce must already be committed.
HANDOFF_FUNCTIONS = frozenset({"app.services.conversation.event_stream::RedisStreamFrames.publish"})
#: Keywords that make a Redis call a step of its own: a read that blocks until data arrives
#: (XREAD block=), and a lock other workers see at once and a rollback cannot release (SET nx=).
STEP_KEYWORDS = frozenset({"block", "nx"})
#: Errors a repository write raises, and their bases: a try that catches one and carries on recovers from a failed write.
REPOSITORY_ERRORS = frozenset(
    {"RepositoryError", "AlreadyExistsError", "Exception", "BaseException"}
)
_SQL_BUILDERS = frozenset({"insert", "update", "delete", "pg_insert"})
_WRITE_SQL = re.compile(r"\b(INSERT|UPDATE|DELETE)\b", re.IGNORECASE)


def _builds_write(method: ast.AST, module: Module, index: CallIndex, depth: int = 0) -> bool:
    """Whether method builds an INSERT, UPDATE or DELETE, itself or through a db-layer helper function."""
    for node in ast.walk(method):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and _is_sql_builder(func.id, module):
            return True
        if (
            isinstance(func, ast.Name)
            and depth < 4
            and _helper_builds_write(func.id, module, index, depth)
        ):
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


def _helper_builds_write(name: str, module: Module, index: CallIndex, depth: int) -> bool:
    target = index.name_in(module, name)
    found = index.split(target) if target and target.startswith("app.db.") else None
    if found is None:
        return False
    helper = found[0].functions.get(found[1])
    return helper is not None and _builds_write(helper.node, found[0], index, depth + 1)


def _is_sql_builder(name: str, module: Module) -> bool:
    """Whether name is SQLAlchemy's insert, update or delete, under whatever alias the module imports it."""
    source = module.imports.get(name)
    if source is None:
        return name in _SQL_BUILDERS
    return source.split(".")[0] == "sqlalchemy" and source.rpartition(".")[2] in _SQL_BUILDERS


def _self_calls(method: ast.AST) -> set[str]:
    return {
        node.func.attr
        for node in ast.walk(method)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "self"
    }


def repository_writes(index: CallIndex) -> dict[str, frozenset[str]]:
    """Map each repository singleton's dotted name to the public methods of its class that write."""
    out: dict[str, frozenset[str]] = {}
    for module in index.modules.values():
        if not module.name.startswith("app.db.repositories."):
            continue
        for singleton in module.instances:
            cls = index.instance_class(f"{module.name}.{singleton}")
            if cls is None:
                continue
            methods = _class_methods(index, cls)
            writes = {
                name for name, (body, home) in methods.items() if _builds_write(body, home, index)
            }
            grew = True
            while grew:
                grew = False
                for name, (body, _) in methods.items():
                    if name not in writes and _self_calls(body) & writes:
                        writes.add(name)
                        grew = True
            out[f"{module.name}.{singleton}"] = frozenset(
                w for w in writes if not w.startswith("_")
            )
    return out


def _class_methods(index: CallIndex, cls: str, depth: int = 0) -> dict[str, tuple[ast.AST, Module]]:
    found = index.split(cls)
    if found is None or depth > 8:
        return {}
    module, name = found
    node = module.classes.get(name)
    if node is None:
        return {}
    out: dict[str, tuple[ast.AST, Module]] = {}
    for base in node.bases:
        base_expr = base.value if isinstance(base, ast.Subscript) else base
        if isinstance(base_expr, ast.Name) and (target := index.name_in(module, base_expr.id)):
            out.update(_class_methods(index, target, depth + 1))
    for item in node.body:
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
            out[item.name] = (item, module)
    return out


def _is_unit(function: Function) -> bool:
    """Whether function is decorated @unit_of_work: its whole body is one transaction."""
    for decorator in function.node.decorator_list:
        name = decorator.id if isinstance(decorator, ast.Name) else getattr(decorator, "attr", None)
        if name == UNIT:
            return True
    return False


def _chain(func: ast.expr) -> tuple[str, list[str]] | None:
    attrs: list[str] = []
    while isinstance(func, ast.Attribute):
        attrs.insert(0, func.attr)
        func = func.value
    return (func.id, attrs) if isinstance(func, ast.Name) else None


def _is_slow_package(dotted: str) -> bool:
    return dotted.split(".")[0] in SLOW_PACKAGES


@dataclass
class _Compiler:
    """Compiles one function's body to the writes, slow calls and app calls along its paths."""

    index: CallIndex
    writes: dict[str, frozenset[str]]
    function: Function
    module: Module
    slow_handles: set[str]
    callees: set[str]
    local_classes: dict[str, str]

    def resolve(self, call: ast.Call, awaited: bool) -> Node | None:
        """Classify a call as a repository write, an awaited slow call, a call into the app, or none of those."""
        effect = self._classify(call)
        if isinstance(effect, Effect) and effect.path is SLOW and not awaited:
            return None
        return effect

    def _classify(self, call: ast.Call) -> Node | None:
        here = label(call)
        attr = call.func.attr if isinstance(call.func, ast.Attribute) else ""
        if (
            any(k.arg in STEP_KEYWORDS for k in call.keywords)
            or attr in SLOW_METHODS | ENQUEUE_METHODS
        ):
            return Effect(here, SLOW)
        chain = _chain(call.func)
        if chain is not None:
            return self._named(*chain, here)
        receiver = call.func.value if isinstance(call.func, ast.Attribute) else None
        owner = _returned_class(self.index, self.module, receiver) if receiver else None
        return self._dispatch(owner, attr, here) if owner else None

    def _named(self, root: str, attrs: list[str], here: str) -> Node | None:
        """Resolve a call on a dotted name: a nested def, a slow client, self, a typed local, or a module symbol."""
        nested = None if attrs else self._nested(root)
        if nested is not None:
            return self._call(nested, here)
        if root in self.slow_handles:
            return Effect(here, SLOW)
        owner: str | None = None
        if root in {"self", "cls"} and self.function.cls and len(attrs) in {1, 2}:
            owner = f"{self.module.name}.{self.function.cls}"
            if len(attrs) == 2:
                owner = self.index.attribute_class(owner, attrs[0])
            return self._dispatch(owner, attrs[-1], here) if owner else None
        if root in self.local_classes and len(attrs) == 1:
            return self._dispatch(self.local_classes[root], attrs[0], here)
        target = self.index.name_in(self.module, root)
        return self._resolve_dotted(target, attrs, here) if target else None

    def _resolve_dotted(self, target: str, attrs: list[str], here: str) -> Effect | None:
        if len(attrs) == 1 and attrs[0] in self.writes.get(target, frozenset()):
            return Effect(here, WritePath(False, (here,), (here,), (here,)))
        if target in self.writes:
            return None
        if _is_slow_package(target) or ".".join([target, *attrs]) in SLOW_CALLS:
            return Effect(here, SLOW)
        dotted = target
        for i, attr in enumerate(attrs):
            if dotted in self.index.modules:
                dotted = self.index.symbol(f"{dotted}.{attr}")
                continue
            owner = self.index.instance_class(dotted) or dotted
            if i == len(attrs) - 1:
                method = self.index.method(owner, attr)
                return self._call(method, here) if method else None
            return None
        found = self.index.split(dotted)
        if found is None:
            return None
        module, name = found
        return self._call(module.functions.get(name), here)

    def _dispatch(self, owner: str, name: str, here: str) -> Node | None:
        """Return a call of name on an owner instance: any override in the app may run."""
        arms = [effect for m in self.index.dispatch(owner, name) if (effect := self._call(m, here))]
        if not arms:
            return None
        return arms[0] if len(arms) == 1 else Choice(tuple(arms))

    def _nested(self, name: str) -> Function | None:
        scope: Function | None = self.function
        while scope is not None:
            if name in scope.nested:
                return scope.nested[name]
            scope = scope.parent
        return None

    def _call(self, callee: Function | None, here: str) -> Effect | None:
        if callee is None:
            return None
        if callee.key in HANDOFF_FUNCTIONS:
            return Effect(here, SLOW)
        self.callees.add(callee.key)
        return Effect(here, callee=callee.key)

    def expression(self, node: ast.AST | None, awaited: bool = False) -> Seq:
        """Return the effects of evaluating node, arguments before the call they feed."""
        out: list[Node] = []
        if node is not None:
            self._collect(node, out, awaited)
        return Seq(tuple(out))

    def _collect(self, node: ast.AST, out: list[Node], awaited: bool) -> None:
        """Collect effects; awaited holds for an awaited call and the calls it is handed (wait_for, gather)."""
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            return
        if isinstance(node, ast.Call):
            self._collect(node.func, out, awaited=False)
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                inner = arg.value if isinstance(arg, ast.Starred) else arg
                if not awaited and self._hands_off(inner):
                    continue
                self._collect(inner, out, awaited)
            if (effect := self.resolve(node, awaited)) is not None:
                out.append(effect)
            return
        for child in ast.iter_child_nodes(node):
            self._collect(child, out, awaited=isinstance(node, ast.Await))

    def _hands_off(self, arg: ast.expr) -> bool:
        """Whether arg is a coroutine handed to a call that is not awaited: it runs later, in a task of its own."""
        if not isinstance(arg, ast.Call):
            return False
        effect = self._classify(arg)
        arms = effect.arms if isinstance(effect, Choice) else (effect,)
        for arm in arms:
            if isinstance(arm, Effect) and arm.path is not None and arm.path.pre:
                return True
            if (
                isinstance(arm, Effect)
                and arm.callee is not None
                and self.index.is_async(arm.callee)
            ):
                return True
        return False

    def block(self, statements: list[ast.stmt]) -> Seq:
        return Seq(tuple(self.statement(s) for s in statements))

    def statement(self, node: ast.stmt) -> Node:
        """Return one statement's node; only one arm of an if or match runs, and a loop counts one item."""
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                out: Node = Seq(())
            case ast.Return() | ast.Raise():
                value = node.value if isinstance(node, ast.Return) else node.exc
                out = End(self.expression(value), leaves_function=True)
            case ast.Continue() | ast.Break():
                out = End(Seq(()), leaves_function=False)
            case ast.If():
                arms = Choice((self.block(node.body), self.block(node.orelse)))
                out = Seq((self.expression(node.test), arms))
            case ast.Match():
                cases = Choice(tuple(self.block(case.body) for case in node.cases) + (Seq(()),))
                out = Seq((self.expression(node.subject), cases))
            case ast.For() | ast.AsyncFor() | ast.While():
                head = node.iter if isinstance(node, ast.For | ast.AsyncFor) else node.test
                head_effects = self.expression(head, awaited=isinstance(node, ast.AsyncFor))
                out = Loop(head_effects, self.block(node.body), self.block(node.orelse))
            case ast.Try() | ast.TryStar():
                out = self._try(node)
            case ast.With() | ast.AsyncWith():
                out = self._with(node)
            case _:
                out = self.expression(node)
        return out

    def _try(self, node: ast.Try | ast.TryStar) -> Node:
        handlers = tuple(self.block(h.body) for h in node.handlers)
        compiled = Try(
            self.block(node.body), handlers, self.block(node.orelse), self.block(node.finalbody)
        )
        return (
            Recovering(compiled) if _recovers_from_a_failed_write(node, self.module) else compiled
        )

    def _with(self, node: ast.With | ast.AsyncWith) -> Node:
        entered = isinstance(node, ast.AsyncWith)
        head = Seq(tuple(self.expression(item.context_expr, entered) for item in node.items))
        return Seq((head, self.block(node.body)))


def _recovers_from_a_failed_write(node: ast.Try | ast.TryStar, module: Module) -> bool:
    """Whether a handler catches a repository error and carries on.

    A failed statement aborts the transaction it runs in, so a write whose failure is caught
    and recovered from cannot share a unit: it commits alone, a boundary like a slow call.
    """
    for handler in node.handlers:
        if handler.type is not None and not _catches_repository_error(handler.type, module):
            continue
        if not (handler.body and isinstance(handler.body[-1], ast.Raise)):
            return True
    return False


def _catches_repository_error(caught: ast.expr | None, module: Module) -> bool:
    if isinstance(caught, ast.Tuple):
        return any(_catches_repository_error(e, module) for e in caught.elts)
    if not isinstance(caught, ast.Name):
        return False
    if caught.id in REPOSITORY_ERRORS:
        return True
    for statement in module.tree.body:
        if (
            isinstance(statement, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == caught.id for t in statement.targets)
            and isinstance(statement.value, ast.Tuple)
        ):
            return _catches_repository_error(statement.value, module)
    return False


def _type_alias(index: CallIndex, target: str) -> Iterator[tuple[Module, ast.expr]]:
    """Yield what a type alias of the app stands for, with the module that spells it."""
    if (found := index.split(target)) is None:
        return
    module, name = found
    for node in module.tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
            and ast.unparse(node.annotation) == "TypeAlias"
        ):
            yield module, node.value


def _slow_handles(index: CallIndex, module: Module, function: Function) -> set[str]:
    """Names bound to a client of a slow package, a parameter typed as one included: calls on them leave the process."""

    def slow(expr: ast.AST, home: Module = module) -> bool:
        names = (node.id for node in ast.walk(expr) if isinstance(node, ast.Name))
        targets = [index.name_in(home, name) or f"{home.name}.{name}" for name in names]
        return any(
            _is_slow_package(target)
            or any(slow(alias, at) for at, alias in _type_alias(index, target))
            for target in targets
        )

    arguments = function.node.args
    handles = {
        arg.arg
        for arg in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        if arg.annotation is not None and slow(arg.annotation)
    }
    for node in ast.walk(function.node):
        if isinstance(node, ast.Assign) and slow(node.value):
            handles |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.With | ast.AsyncWith):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name) and slow(item.context_expr):
                    handles.add(item.optional_vars.id)
    return handles


def _local_classes(index: CallIndex, module: Module, function: Function) -> dict[str, str]:
    """Map each parameter or local whose annotation names an app class to that class."""
    out: dict[str, str] = {}
    args = function.node.args
    for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
        if (cls := index.class_of(module, arg.annotation)) is not None:
            out[arg.arg] = cls
    for node in ast.walk(function.node):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if (cls := index.class_of(module, node.annotation)) is not None:
                out[node.target.id] = cls
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and (cls := _returned_class(index, module, node.value)):
                out.setdefault(target.id, cls)
    return out


def _returned_class(index: CallIndex, module: Module, value: ast.expr) -> str | None:
    """Return the app class a call's callee is annotated to return, for x = f() or x = await f()."""
    call = value.value if isinstance(value, ast.Await) else value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)):
        return None
    target = index.name_in(module, call.func.id)
    found = index.split(target) if target else None
    if found is None:
        return None
    callee = found[0].functions.get(found[1])
    return index.class_of(found[0], callee.node.returns) if callee else None


@dataclass
class Analysis:
    """Every app function's compiled body and its fixed-point path summary."""

    bodies: dict[str, Seq]
    functions: dict[str, Function]
    summaries: dict[str, Paths]

    def summary(self, key: str) -> Paths:
        return self.summaries.get(key, single(EMPTY))


def analyse(index: CallIndex) -> Analysis:
    """Compile every function and iterate summaries until no function's paths change."""
    writes = repository_writes(index)
    bodies: dict[str, Seq] = {}
    functions: dict[str, Function] = {}
    callers: dict[str, set[str]] = {}
    for function in index.functions():
        if function.module.startswith("app.db.repositories."):
            continue
        module = index.modules[function.module]
        compiler = _Compiler(
            index,
            writes,
            function,
            module,
            _slow_handles(index, module, function),
            set(),
            _local_classes(index, module, function),
        )
        body = compiler.block(function.node.body)
        if _is_unit(function):
            body = Seq((Unit(f"unit_of_work:{function.node.lineno}", Seq(()), body),))
        bodies[function.key] = body
        functions[function.key] = function
        for callee in compiler.callees:
            callers.setdefault(callee, set()).add(function.key)
    analysis = Analysis(bodies, functions, {})
    pending = list(bodies)
    queued = set(pending)
    while pending:
        key = pending.pop()
        queued.discard(key)
        outcome = run(bodies[key], single(EMPTY), analysis.summary)
        paths = union(outcome.through, outcome.ended)
        if key in analysis.summaries and paths.keys() == analysis.summaries[key].keys():
            continue
        analysis.summaries[key] = paths
        for caller in callers.get(key, ()):
            if caller not in queued:
                queued.add(caller)
                pending.append(caller)
    return analysis


def _app_root(files: list[Path]) -> Path | None:
    for path in files:
        rel = app_relative(path)
        if rel is not None and path.as_posix().endswith(rel):
            return Path(path.as_posix().removesuffix(rel))
    return None


def check(files: list[Path]) -> list[Violation]:
    """Flag every function that reaches two writes with no slow call between them outside a unit."""
    app_root = _app_root(files)
    if app_root is None or not (app_root / REPOSITORIES).is_dir():
        return []
    wanted = {
        path.resolve()
        for path in files
        if (rel := app_relative(path)) and not rel.startswith("db/")
    }
    if not wanted:
        return []
    index = CallIndex.read(app_root)
    analysis = analyse(index)
    violations: list[Violation] = []
    for key, function in analysis.functions.items():
        path = index.modules[function.module].path
        if path.resolve() not in wanted:
            continue
        worst = max((p.worst for p in analysis.summary(key).values()), key=len)
        if len(worst) < 2:
            continue
        line = int(worst[0].rpartition(":")[2])
        named = ", ".join(w.rpartition(":")[0] for w in worst)
        violations.append(
            Violation(
                path=path,
                line=line,
                detail=f"{function.qualname}() reaches repository writes with no slow call between them outside a unit ({named})",
                fix="make the writes one @unit_of_work function (app/db/unit_of_work.py) so they commit together",
            )
        )
    return violations
