"""Build the scratch Postgres database the schema gates read, and check what tbls cannot.

`fresh` drops and recreates the scratch database on POSTGRES_URL's server, migrates it to
head with the app's Alembic migrations, and prints its DSN (tbls lints and draws it).
`check` asserts, on that database, four rules no linter knows: every table has a primary
key, every JSONB column has a comment, every table with updated_at carries the
touch_updated_at trigger, and every table moved from Mongo carries the rollback delete log.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

import psycopg

API_DIR = Path(__file__).resolve().parents[2] / "apps" / "api"
SCRATCH_DB = "gaia_schema_scratch"
LOCAL_SERVER = "postgresql://postgres:postgres@localhost:5432/postgres"  # pragma: allowlist secret
#: Tables Alembic owns that never lived in Mongo, so they carry no rollback delete log.
NATIVE_TABLES = frozenset(
    {
        "alembic_version",
        "row_tombstones",
        "deploy_steps",
        "oauth_tokens",
        "mcp_credentials",
        "bridge_devices",
        "bridge_device_mcp_servers",
        "memories",
        "memory_vectors",
        "memory_entities",
        "memory_entity_links",
        "memory_graph_edges",
        "memory_episodes",
        "memory_documents",
        # Embeddings: rebuilt from their source rows by the vector catch-up, never exported back.
        "memory_embeddings",
        "memory_episode_embeddings",
        "memory_episode_entries",
        "memory_conversation_chunks",
        "todo_embeddings",
        "canvas_embeddings",
        "document_embeddings",
        "catalog_embeddings",
        "public_integration_embeddings",
    }
)
ROLLBACK_TRIGGER = "rollback_log_delete"
TOUCH_TRIGGER = "touch_updated_at"

TABLES_WITHOUT_PK = """
SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname = 'public'
  AND NOT EXISTS (SELECT 1 FROM pg_constraint p WHERE p.conrelid = c.oid AND p.contype = 'p')
ORDER BY 1
"""
JSONB_WITHOUT_COMMENT = """
SELECT c.relname || '.' || a.attname FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
  AND a.atttypid = 'jsonb'::regtype AND col_description(c.oid, a.attnum) IS NULL
ORDER BY 1
"""
TRIGGERS_BY_TABLE = """
SELECT c.relname, array_agg(t.tgname::text) FILTER (WHERE t.tgname IS NOT NULL),
  EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'updated_at'
          AND NOT a.attisdropped)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_trigger t ON t.tgrelid = c.oid AND NOT t.tgisinternal
WHERE c.relkind = 'r' AND n.nspname = 'public'
GROUP BY c.relname, c.oid ORDER BY 1
"""


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    scheme = parts.scheme.split("+", 1)[0]
    return urlunsplit(parts._replace(scheme=scheme, path=f"/{database}"))


def fresh(server_url: str) -> str:
    """Recreate the scratch database, migrate it to head, and return its DSN."""
    with psycopg.connect(_with_database(server_url, "postgres"), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {SCRATCH_DB} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {SCRATCH_DB}")
    scratch = _with_database(server_url, SCRATCH_DB)
    subprocess.run(
        # Under the suite's hermetic settings, so no deployment secret is needed to migrate.
        [sys.executable, "scripts/alembic_offline.py", "upgrade", "head"],
        cwd=API_DIR,
        env={**os.environ, "POSTGRES_URL": scratch},
        check=True,
        stdout=sys.stderr,
    )
    return scratch


def check(server_url: str) -> list[str]:
    """Return every violation of the four rules on the scratch database."""
    with psycopg.connect(_with_database(server_url, SCRATCH_DB)) as conn:
        problems = [
            f"{table}: no primary key" for (table,) in conn.execute(TABLES_WITHOUT_PK).fetchall()
        ]
        problems += [
            f"{column}: JSONB column without a comment saying what it holds"
            for (column,) in conn.execute(JSONB_WITHOUT_COMMENT).fetchall()
        ]
        for table, triggers, has_updated_at in conn.execute(TRIGGERS_BY_TABLE).fetchall():
            present = set(triggers or ())
            if has_updated_at and TOUCH_TRIGGER not in present:
                problems.append(f"{table}: updated_at without the {TOUCH_TRIGGER} trigger")
            if table not in NATIVE_TABLES and ROLLBACK_TRIGGER not in present:
                problems.append(f"{table}: missing the {ROLLBACK_TRIGGER} trigger")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("fresh", "check"))
    args = parser.parse_args()
    server_url = os.environ.get("POSTGRES_URL") or LOCAL_SERVER
    if args.command == "fresh":
        print(fresh(server_url))
        return 0
    problems = check(server_url)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
