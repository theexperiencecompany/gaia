"""Guard GAIA's agent harness invariants that regress cost, speed, caching, or safety.

Four static AST checks over ``apps/api/app/``:

1. R1: no ``.with_config(...)`` called inside ``__init__`` or at module scope.
   Binding a shared model or middleware with ``.with_config`` captures the active
   run's callbacks and Langfuse trace and streams every later user's tokens into
   that dead run. Use ``RunnableBinding(bound=model, config=...)`` instead.
2. R2: no ``http2=True`` keyword argument on HTTP clients.
   Single-socket HTTP/2 multiplexing caused head-of-line stalls across concurrent
   LLM and embedding requests. Keep HTTP/1.1 connection pooling.
3. R3: every internal ``ToolSpace(...)`` in ``sandbox_execute.py`` and every
   ``ToolSpace(...)`` in ``batch_read_tool.py`` / ``read_script_tool.py`` must
   explicitly pass ``enforce_hil_policy=True`` (and ``AllowedEffect.READ_ONLY``
   for the read-only tools) so approval-requiring writes can never bypass HIL.
4. R4: no ``gemini-embedding`` model literal or ``GEMINI_EMBEDDING_MODEL`` import
   inside ``app/agents/`` or ``app/override/``. Hot-path tool retrieval uses local
   lexical/zero-latency selection; re-introducing Gemini embeddings adds ~600ms
   and extra API spend per turn.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation, app_relative, parse_module

RULE = "harness-hygiene"
WHY = "shared .with_config, http2=True, unenforced sandbox HIL, and hot-path Gemini embeddings regress cost, latency, tracing, or safety"
DOC = "tools/lints/README.md#harness-hygiene"

_SANDBOX_ENDPOINT = "api/v1/endpoints/sandbox_execute.py"
_READ_ONLY_TOOLS = frozenset(
    {
        "agents/tools/execute/batch_read_tool.py",
        "agents/tools/execute/read_script_tool.py",
    }
)
_HOT_PATH_PREFIXES = ("agents/", "override/")
_CATALOG_EMBEDDING_OWNER = "agents/tools/core/store.py"


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def _is_const_true(expr: ast.expr | None) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is True


def _is_attr_pair(expr: ast.expr | None, owner: str, attr: str) -> bool:
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == attr
        and isinstance(expr.value, ast.Name)
        and expr.value.id == owner
    )


def _walk_scope_for_with_config(nodes: list[ast.stmt]) -> list[tuple[int, str, str]]:
    """Find ``.with_config(...)`` calls in module body or ``__init__`` without descending into nested defs."""
    hits: list[tuple[int, str, str]] = []
    stack: list[ast.AST] = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "with_config"
        ):
            hits.append(
                (
                    node.lineno,
                    "calls .with_config() in shared init/module scope, which pins an active run's callbacks and trace",
                    "replace model.with_config(cfg) with RunnableBinding(bound=model, config=cfg)",
                )
            )
        stack.extend(ast.iter_child_nodes(node))
    return hits


def _r1_shared_with_config(tree: ast.Module) -> list[tuple[int, str, str]]:
    hits = _walk_scope_for_with_config(tree.body)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == "__init__":
            hits.extend(_walk_scope_for_with_config(node.body))
    return hits


def _r2_http2_true(tree: ast.Module) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_const_true(_kw(node, "http2")):
            hits.append(
                (
                    node.lineno,
                    "sets http2=True, which causes single-socket head-of-line stalls under concurrent LLM load",
                    "remove http2=True (or set http2=False) to keep HTTP/1.1 connection pooling",
                )
            )
    return hits


def _r3_sandbox_hil(tree: ast.Module, app_rel: str) -> list[tuple[int, str, str]]:
    if app_rel != _SANDBOX_ENDPOINT and app_rel not in _READ_ONLY_TOOLS:
        return []
    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_tool_space = (isinstance(func, ast.Name) and func.id == "ToolSpace") or (
            isinstance(func, ast.Attribute) and func.attr == "ToolSpace"
        )
        if not is_tool_space:
            continue
        if app_rel == _SANDBOX_ENDPOINT:
            if _is_attr_pair(_kw(node, "exposure"), "Exposure", "INTERNAL") and not _is_const_true(
                _kw(node, "enforce_hil_policy")
            ):
                hits.append(
                    (
                        node.lineno,
                        "internal sandbox ToolSpace omits enforce_hil_policy=True, allowing scripts to bypass HIL approval",
                        "pass enforce_hil_policy=True on the internal sandbox ToolSpace",
                    )
                )
        else:
            if not _is_const_true(_kw(node, "enforce_hil_policy")):
                hits.append(
                    (
                        node.lineno,
                        "read-only tool ToolSpace omits enforce_hil_policy=True",
                        "pass enforce_hil_policy=True on the read-only ToolSpace",
                    )
                )
            if not _is_attr_pair(_kw(node, "effect"), "AllowedEffect", "READ_ONLY"):
                hits.append(
                    (
                        node.lineno,
                        "read-only tool ToolSpace does not pin effect=AllowedEffect.READ_ONLY",
                        "pass effect=AllowedEffect.READ_ONLY on the read-only ToolSpace",
                    )
                )
    return hits


def _r4_hotpath_gemini_embedding(tree: ast.Module, app_rel: str) -> list[tuple[int, str, str]]:
    if not app_rel.startswith(_HOT_PATH_PREFIXES) or app_rel == _CATALOG_EMBEDDING_OWNER:
        return []
    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and "gemini-embedding" in node.value.lower()
        ):
            hits.append(
                (
                    node.lineno,
                    f"references {node.value!r} in agent hot path (adds ~600ms latency and extra API cost)",
                    "use local zero-latency selection/prebinding instead of Gemini embeddings in app/agents/ or app/override/",
                )
            )
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "GEMINI_EMBEDDING_MODEL":
                    hits.append(
                        (
                            node.lineno,
                            "imports GEMINI_EMBEDDING_MODEL in agent hot path",
                            "remove Gemini embedding dependency from app/agents/ or app/override/",
                        )
                    )
    return hits


def check(files: list[Path]) -> list[Violation]:
    """Flag harness regressions in caching, latency, tracing, and sandbox HIL enforcement."""
    violations: list[Violation] = []
    for path in files:
        app_rel = app_relative(path)
        if app_rel is None:
            continue
        tree = parse_module(path)
        hits = sorted(
            [
                *_r1_shared_with_config(tree),
                *_r2_http2_true(tree),
                *_r3_sandbox_hil(tree, app_rel),
                *_r4_hotpath_gemini_embedding(tree, app_rel),
            ]
        )
        violations.extend(
            Violation(path=path, line=line, detail=detail, fix=fix) for line, detail, fix in hits
        )
    return violations
