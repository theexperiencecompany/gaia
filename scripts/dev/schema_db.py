"""Build the scratch Postgres database the schema gates read, and check what tbls cannot.

`fresh` drops and recreates the scratch database on POSTGRES_URL's server, migrates it to
head with the app's Alembic migrations, and prints its DSN (tbls lints and draws it).
`check` asserts, on that database, three rules no linter knows: every table has a primary
key, every JSONB column has a comment, and every table moved from Mongo carries both
rollback triggers.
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
#: Tables Alembic owns that never lived in Mongo, so they carry no rollback triggers.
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
    }
)
ROLLBACK_TRIGGERS = frozenset({"rollback_touch_updated_at", "rollback_log_delete"})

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
  AND c.relname <> ALL(%(native)s)
ORDER BY 1
"""
TRIGGERS_BY_TABLE = """
SELECT c.relname, array_agg(t.tgname::text) FILTER (WHERE t.tgname IS NOT NULL)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_trigger t ON t.tgrelid = c.oid AND NOT t.tgisinternal
WHERE c.relkind = 'r' AND n.nspname = 'public' AND c.relname <> ALL(%(native)s)
GROUP BY c.relname ORDER BY 1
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
        ["alembic", "upgrade", "head"],
        cwd=API_DIR,
        env={**os.environ, "POSTGRES_URL": scratch},
        check=True,
        stdout=sys.stderr,
    )
    return scratch


def check(server_url: str) -> list[str]:
    """Return every violation of the three rules on the scratch database."""
    native = {"native": sorted(NATIVE_TABLES)}
    with psycopg.connect(_with_database(server_url, SCRATCH_DB)) as conn:
        problems = [
            f"{table}: no primary key" for (table,) in conn.execute(TABLES_WITHOUT_PK).fetchall()
        ]
        problems += [
            f"{column}: JSONB column without a comment saying what it holds"
            for (column,) in conn.execute(JSONB_WITHOUT_COMMENT, native).fetchall()
        ]
        for table, triggers in conn.execute(TRIGGERS_BY_TABLE, native).fetchall():
            missing = ROLLBACK_TRIGGERS - set(triggers or ())
            if missing:
                problems.append(f"{table}: missing rollback trigger(s) {sorted(missing)}")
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
