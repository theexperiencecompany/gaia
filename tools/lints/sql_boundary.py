"""SQL lives in app/db/ — enforce it, as repository-boundaries does for Mongo.

The Postgres repositories (app/db/repositories/postgres_base.py) and the unit of work
(app/db/unit_of_work.py) are the only path to Postgres: a service opens a unit of work and calls
repositories, and never holds a statement, a session or a connection. Two lines hold that:

1. sqlalchemy, asyncpg, psycopg and psycopg_pool may be imported only inside app/db/ and
   app/scripts/ (operational one-shot tooling, the same exemption repository-boundaries makes).
2. The connection accessors of app.db.postgresql (get_db_session, get_postgresql_engine) may be
   imported only there too; startup and shutdown (init_ / close_postgresql_*) stay free.

SQL_BOUNDARY_ALLOWLIST is a ratchet of the call sites that predate the rule: each entry leaves
when its domain moves behind a repository, and none is ever added.
"""

from __future__ import annotations

import ast
from pathlib import Path

from _common import Violation

RULE = "sql-boundary"
WHY = "SQL, sessions and connections live in app/db/; services reach Postgres through repositories and a unit of work"
DOC = "tools/lints/README.md#sql-boundary"

_ALLOWED_DIRS = ("db/", "scripts/")
_DRIVER_ROOTS = frozenset({"sqlalchemy", "asyncpg", "psycopg", "psycopg_pool"})
_POSTGRES_MODULE = "app.db.postgresql"
_CONNECTION_ACCESSORS = frozenset({"get_db_session", "get_postgresql_engine"})

SQL_BOUNDARY_ALLOWLIST: frozenset[str] = frozenset(
    {
        # The memory store's own data-access layer, written before app/db/repositories held SQL.
        "memory/pg_store/_session.py",
        "memory/pg_store/documents.py",
        "memory/pg_store/episodes.py",
        "memory/pg_store/graph.py",
        "memory/pg_store/maintenance.py",
        "memory/pg_store/memories.py",
        "memory/pg_store/vectors.py",
        # Tables that predate app/db/tables; they move there with their domain's port.
        "models/db_oauth.py",
        "models/device.py",
        "models/memory_db_models.py",
        # Services that query those pre-Alembic tables directly.
        "services/device/device_service.py",
        "services/integrations/custom_crud.py",
        "services/mcp/mcp_token_store.py",
        # The readiness probe's SELECT 1.
        "services/readiness.py",
        # LangGraph's checkpointer pool: LangGraph's tables, not GAIA's.
        "agents/core/graph_builder/checkpointer_manager.py",
        "services/conversation_service.py",
        "workers/tasks/checkpoint_retention_tasks.py",
    }
)


def _app_relative(path: Path) -> str | None:
    """Path relative to the app/ package root, e.g. services/notes_service.py."""
    posix = path.as_posix()
    marker = "/app/"
    idx = posix.rfind(marker)
    if idx == -1:
        return posix if posix.startswith("app/") else None
    return posix[idx + len(marker) :]


def _offending_imports(tree: ast.Module) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            hits.extend(
                (node.lineno, f"import {alias.name}")
                for alias in node.names
                if alias.name.split(".")[0] in _DRIVER_ROOTS
            )
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in _DRIVER_ROOTS:
                hits.append((node.lineno, f"from {node.module} import ..."))
            elif node.module == _POSTGRES_MODULE:
                hits.extend(
                    (node.lineno, f"from {_POSTGRES_MODULE} import {alias.name}")
                    for alias in node.names
                    if alias.name in _CONNECTION_ACCESSORS
                )
    return hits


def check(files: list[Path]) -> list[Violation]:
    """Flag SQL driver imports and connection accessors outside app/db/ in files."""
    violations: list[Violation] = []
    for path in files:
        app_rel = _app_relative(path)
        if app_rel is None or app_rel.startswith(_ALLOWED_DIRS):
            continue
        if app_rel in SQL_BOUNDARY_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        violations.extend(
            Violation(
                path=path,
                line=line,
                detail=f"reaches Postgres outside app/db/ ({detail})",
                fix="call the domain's Postgres repository inside 'async with unit_of_work()' "
                "(app/db/unit_of_work.py); statements and connections stay in app/db/",
            )
            for line, detail in _offending_imports(tree)
        )
    return violations
