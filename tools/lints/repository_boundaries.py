"""The repository layer is the only path to the database: hold its typed boundary.

``app/db/repositories/CLAUDE.md``: services reach Postgres through typed domain
repositories; rows and dict-shaped documents never cross that boundary. mypy
strictness alone cannot catch a leak (a strict module can still hand a
``dict[str, Any]`` outward), so this AST rule mechanically holds two lines
(sql-boundary holds the third: SQL and connections stay in ``app/db/``):

1. Public methods of classes in ``app/db/repositories/`` must be fully annotated
   with no ``Any`` / ``dict[str, Any]``: the typed boundary is the whole point.
   Underscore-prefixed methods (the subclass seam) are exempt.
2. The entity-cache helpers (``get_cache`` / ``set_cache`` / ``delete_cache`` /
   ``delete_cache_by_pattern`` / ``get_and_delete_cache``) may be imported only
   inside ``app/db/`` (the repository ``CachePolicy`` machinery) and
   ``app/decorators/`` (the ``@Cacheable`` / ``@CacheInvalidator`` machinery),
   plus a ratchet allowlist of the *non-entity* caches that legitimately cache by
   hand (aggregate rollups, tokens, external-data / derived-display caches). This
   stops a NEW service from hand-caching a repository-managed entity behind the
   repository's back, where it would drift from the entity CachePolicy. The raw
   ``redis_cache`` client (locks / rate-limits) is a different concern, not banned.

Check 2 carries a ratchet ``ALLOWLIST``: entries are removed as caches retire,
never added. A new violation cannot be allowlisted away; it must be fixed.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation

RULE = "repository-boundaries"
WHY = "services reach the database through typed repositories; rows and untyped dicts must not cross the boundary"
DOC = "tools/lints/README.md#repository-boundaries"

# The entity-cache helpers that must not be hand-called outside the cache layers.
# (``redis_cache`` — the raw client for locks / rate-limits — is deliberately absent.)
_CACHE_MODULE = "app.db.redis"
_CACHE_FUNCS = frozenset(
    {"get_cache", "set_cache", "delete_cache", "delete_cache_by_pattern", "get_and_delete_cache"}
)
_CACHE_ALLOWED_DIRS = ("db/", "decorators/")

# Ratchet allowlist: the NON-entity caches that legitimately call the cache helpers
# by hand — aggregate rollups, tokens, and external-data / derived-display caches.
# None of these cache a repository-managed entity (those live in the repos'
# CachePolicy). Entries are removed if a cache is retired; new ones are not added —
# a new hand-cache in a service must justify itself, not be allowlisted away.
CACHE_CALL_ALLOWLIST: frozenset[str] = frozenset(
    {
        # utils/ — custom-MCP display metadata (name/icon)
        "utils/agent_utils.py",
        # external-data / derived caches (web, weather, favicon, research)
        "agents/tools/research_tool.py",
        "utils/favicon_utils.py",
        "utils/internet_utils.py",
        "utils/weather_utils.py",
        # memory retrieval / context / consolidation caches (not entity docs)
        "memory/consolidation.py",
        "memory/context.py",
        "memory/retrieval.py",
        # tokens / auth / short-lived handshake caches
        "core/bot_auth_middleware.py",
        "services/connect_link_service.py",
        # Same shape as connect_link_service above and deliberately so: a
        # single-use, 30-minute linking code that is not an entity and has no
        # repository. GETDEL is the single-use guarantee, so the raw helper is
        # the mechanism, not a hand-rolled cache of a stored document.
        "services/platform_link_code_service.py",
        "services/mcp/mcp_token_store.py",
        # per-user / derived aggregate caches + their imperative invalidations
        "api/v1/endpoints/todos.py",
        "services/device/device_service.py",
        "services/email_profile_service.py",
        "services/onboarding/inbox_scan_cache.py",
        # marketplace / MCP-tools aggregate rollups + their cache-busts (Decision 2)
        "services/integrations/community_service.py",
        "services/integrations/integration_connection_service.py",
        "services/integrations/user_integrations.py",
        "services/mcp/mcp_client.py",
        "services/mcp/mcp_tools_service.py",
    }
)


def _app_relative(path: Path) -> str | None:
    """Path relative to the ``app/`` package root, e.g. ``services/notes_service.py``."""
    posix = path.as_posix()
    marker = "/app/"
    idx = posix.rfind(marker)
    if idx == -1:
        return posix if posix.startswith("app/") else None
    return posix[idx + len(marker) :]


def _cache_imports(tree: ast.Module) -> list[tuple[int, str]]:
    """Return imports of the banned entity-cache helpers from ``app.db.redis``."""
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == _CACHE_MODULE:
            banned = sorted(a.name for a in node.names if a.name in _CACHE_FUNCS)
            if banned:
                hits.append((node.lineno, f"from app.db.redis import {', '.join(banned)}"))
    return hits


def _annotation_has_any(annotation: ast.expr) -> bool:
    for node in ast.walk(annotation):
        if isinstance(node, ast.Name) and node.id == "Any":
            return True
        if isinstance(node, ast.Attribute) and node.attr == "Any":
            return True
    return False


def _arg_issue(
    line: int, where: str, arg_name: str, annotation: ast.expr | None
) -> list[tuple[int, str, str]]:
    if annotation is None:
        return [
            (
                line,
                f"public method '{where}' arg '{arg_name}' has no type annotation",
                "annotate every public argument — the repository boundary is fully typed",
            )
        ]
    if _annotation_has_any(annotation):
        return [
            (
                line,
                f"public method '{where}' arg '{arg_name}' is typed Any",
                "use the domain's typed model instead of Any/dict[str, Any]",
            )
        ]
    return []


def _method_issues(
    where: str, item: ast.FunctionDef | ast.AsyncFunctionDef
) -> list[tuple[int, str, str]]:
    hits: list[tuple[int, str, str]] = []
    args = item.args
    for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs]:
        if arg.arg in ("self", "cls"):
            continue
        hits.extend(_arg_issue(item.lineno, where, arg.arg, arg.annotation))
    for special in (args.vararg, args.kwarg):
        if special is not None:
            hits.extend(_arg_issue(item.lineno, where, special.arg, special.annotation))
    if item.returns is None:
        hits.append(
            (
                item.lineno,
                f"public method '{where}' has no return type annotation",
                "annotate the return type — the repository boundary is fully typed",
            )
        )
    elif _annotation_has_any(item.returns):
        hits.append(
            (
                item.lineno,
                f"public method '{where}' returns Any",
                "return a typed document/result model, not Any",
            )
        )
    return hits


def _signature_violations(tree: ast.Module) -> list[tuple[int, str, str]]:
    """(line, detail, fix) for public repository methods that leak Any or lack annotations."""
    hits: list[tuple[int, str, str]] = []
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for item in cls.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if item.name.startswith("_"):
                continue  # underscore = internal subclass seam, exempt
            hits.extend(_method_issues(f"{cls.name}.{item.name}", item))
    return hits


def _cache_violations(path: Path, app_rel: str, tree: ast.Module) -> list[Violation]:
    if any(app_rel.startswith(d) for d in _CACHE_ALLOWED_DIRS):
        return []
    if app_rel in CACHE_CALL_ALLOWLIST:
        return []
    return [
        Violation(
            path=path,
            line=line,
            detail=f"hand-calls the entity-cache helpers outside the cache layers ({detail})",
            fix="cache repository-managed entities via the repository CachePolicy or the "
            "@Cacheable/@CacheInvalidator decorators, not raw get_cache/set_cache/delete_cache",
        )
        for line, detail in _cache_imports(tree)
    ]


def check(files: list[Path]) -> list[Violation]:
    """Flag repository-boundary violations (imports, signatures, hand-caching) in ``files``."""
    violations: list[Violation] = []
    for path in files:
        app_rel = _app_relative(path)
        if app_rel is None:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))

        if app_rel.startswith("db/repositories/"):
            for line, detail, fix in _signature_violations(tree):
                violations.append(Violation(path=path, line=line, detail=detail, fix=fix))

        violations.extend(_cache_violations(path, app_rel, tree))

    return violations
