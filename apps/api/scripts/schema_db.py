"""Build the scratch Postgres database the schema gates read, and check what tbls cannot.

`fresh` drops and recreates the scratch database on POSTGRES_URL's server, migrates it to
head with the app's Alembic migrations, and prints its DSN (tbls lints and draws it).
`check` asserts, on that database, the rules no linter knows (RULES, one query each, plus the
updated_at and rollback triggers) and each role's session timeouts, which `fresh` sets as the
release step does. Each rule names a class of mistake, not a known instance,
so it holds for every table added later.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

import psycopg

from app.db.role_timeouts import LOGIN_ROLE, RoleSettings, role_timeout_statements, role_timeouts
from app.db.tables.release import UpgradeStepRow

API_DIR = Path(__file__).resolve().parents[1]
SCRATCH_DB = "gaia_schema_scratch"
LOCAL_SERVER = "postgresql://postgres:postgres@localhost:5432/postgres"  # pragma: allowlist secret
#: Tables Alembic owns that never lived in Mongo, so they carry no rollback delete log.
NATIVE_TABLES = frozenset(
    {
        "alembic_version",
        "row_tombstones",
        "deploy_steps",
        UpgradeStepRow.__tablename__,
        "mcp_credentials",
        "bridge_devices",
        "bridge_device_mcp_servers",
        "memories",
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

#: Tables no user owns, so they are not reached from users by a cascading key.
GLOBAL_TABLES = frozenset(
    {
        "alembic_version",
        "deploy_steps",
        UpgradeStepRow.__tablename__,
        "row_tombstones",
        # Catalogs and caches shared by every user.
        "catalog_embeddings",
        "composio_toolkits",
        "hil_tool_risk",
        "integration_tools",
        "integrations",
        "public_integration_embeddings",
        "search_urls",
        "subscription_plans",
        "tool_output_shapes",
        "tool_read_only_verdicts",
        # One self-hosted instance's settings and credentials.
        "instance_settings",
        "provider_credentials",
        # Provider webhook deliveries, claimed before the user is known.
        "processed_webhooks",
    }
)
#: Float columns, each holding a value that is approximate by nature.
FLOAT_COLUMNS = frozenset(
    {
        "memories.importance",
        # a classifier's probability, compared against a threshold and never summed
        "todo_watch_gate_skips.certainty",
        "workflow_gate_skips.certainty",
    }
)

PG_INDEX_HEALTH = Path(__file__).resolve().parent / "pg_index_health"
#: pg-index-health findings that are deliberate, each as it prints up to its volatile part (an
#: index size), with the reason.
PG_INDEX_HEALTH_EXEMPT: dict[str, str] = {
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_push": (
        "NULL is a brief with no delivery plan; the delivery_whole CHECK ties it to the plan's other members"
    ),
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_settlement_asked_goal": (
        "NULL is a brief with no delivery plan; the delivery_whole CHECK ties it to the plan's other members"
    ),
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_settlement_winds_down": (
        "NULL is a brief with no delivery plan; the delivery_whole CHECK ties it to the plan's other members"
    ),
    "columns_with_nullable_boolean: integrations | False | boolean | mcp_requires_auth": (
        "NULL is an integration with no MCP server; the mcp_config_whole CHECK ties it to mcp_server_url"
    ),
    "columns_with_nullable_boolean: short_links | False | boolean | snapshot_has_thumbnail": (
        "NULL is a link that pins no file; the snapshot_whole CHECK sets every snapshot field or none"
    ),
    "columns_with_nullable_boolean: users | False | boolean | first_steps_collapsed": (
        "NULL is a user who never touched the checklist, and the user document then has no first_steps"
    ),
    "columns_with_nullable_boolean: users | False | boolean | quiet_hours_enabled": (
        "NULL is a user with no quiet hours configured; a CHECK ties it to the start and end hours"
    ),
    "unique_indexes_with_nullable_columns: briefings | ix_briefings_edition_key": (
        "A brief with no edition (a quiet day's note) has a NULL key, and two of them must not collide"
    ),
    "unique_indexes_with_nullable_columns: e2b_sandboxes | e2b_sandboxes_sandbox_id_key": (
        "NULL until E2B has created the sandbox, so pending rows must not collide"
    ),
    "unique_indexes_with_nullable_columns: files | files_public_id_key": (
        "Most files have no public id, and two NULLs must not collide"
    ),
    "unique_indexes_with_nullable_columns: integrations | "
    "ix_integrations_created_by_mcp_server_url_normalized": (
        "created_by is NULL once its creator's account is deleted; orphaned integrations must not collide"
    ),
    "unique_indexes_with_nullable_columns: short_links | "
    "ix_short_links_user_id_target_conversation_id_target_path": (
        "The partial index's rows are workspace-file links, where the target_shape CHECK sets both columns"
    ),
    "unique_indexes_with_nullable_columns: short_links | ix_short_links_user_id_target_artifact_id": (
        "The partial index's rows set target_artifact_id: one live link per artifact"
    ),
    "unique_indexes_with_nullable_columns: short_links | ix_short_links_user_id_target_briefing_id": (
        "The partial index's rows set target_briefing_id: one live link per briefing"
    ),
    "unique_indexes_with_nullable_columns: short_links | ix_short_links_user_id_target_execution_id": (
        "The partial index's rows set target_execution_id: one live link per execution"
    ),
    "unique_indexes_with_nullable_columns: short_links | ix_short_links_user_id_target_todo_id": (
        "The partial index's rows set target_todo_id: one live link per todo"
    ),
    "unique_indexes_with_nullable_columns: todos | ix_todos_user_id_external_ref_open": (
        "The partial index's rows have an external_ref_id, and the external_ref_whole CHECK sets the source too"
    ),
    "unique_indexes_with_nullable_columns: workflows | workflows_id_user_id_key": (
        "id is the primary key, so the pair is unique whatever user_id holds; it only gives owned references a target"
    ),
}
# Each rule is one query whose rows are violations, and the message each row prints with.
RULES: tuple[tuple[str, str], ...] = (
    (
        "{}: JSONB column without a comment saying what it holds",
        """
SELECT c.relname || '.' || a.attname FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
  AND a.atttypid = 'jsonb'::regtype AND col_description(c.oid, a.attnum) IS NULL
ORDER BY 1
""",
    ),
    (
        # NO ACTION is the default a forgotten ondelete= gets; RESTRICT says it was meant.
        "{}: foreign key without a chosen ON DELETE",
        """
SELECT f.conrelid::regclass || ' ' || f.conname FROM pg_constraint f
WHERE f.contype = 'f' AND f.connamespace = 'public'::regnamespace AND f.confdeltype = 'a'
ORDER BY 1
""",
    ),
    (
        "{}: float column; use numeric, an integer unit, or list it in FLOAT_COLUMNS",
        """
SELECT table_name || '.' || column_name FROM information_schema.columns
WHERE table_schema = 'public' AND data_type IN ('real', 'double precision')
  AND NOT (table_name || '.' || column_name) = ANY (%(float_columns)s)
ORDER BY 1
""",
    ),
    (
        # A unique index covers the prefix's lookups, so the prefix only costs writes.
        "{}: redundant, a prefix of another btree index",
        """
SELECT a.indexrelid::regclass || ' (prefix of ' || b.indexrelid::regclass || ')'
FROM pg_index a JOIN pg_index b ON b.indrelid = a.indrelid AND b.indexrelid <> a.indexrelid
JOIN pg_class ca ON ca.oid = a.indexrelid JOIN pg_class cb ON cb.oid = b.indexrelid
JOIN pg_namespace n ON n.oid = ca.relnamespace
WHERE n.nspname = 'public' AND NOT a.indisunique
  AND a.indpred IS NULL AND b.indpred IS NULL AND a.indexprs IS NULL AND b.indexprs IS NULL
  AND ca.relam = (SELECT oid FROM pg_am WHERE amname = 'btree') AND cb.relam = ca.relam
  AND a.indnkeyatts <= b.indnkeyatts
  AND (a.indkey::int2[])[0:a.indnkeyatts - 1] = (b.indkey::int2[])[0:a.indnkeyatts - 1]
ORDER BY 1
""",
    ),
    (
        # Deleting the account must delete the table's rows.
        "{}: not reached from users by a cascading key, and not in GLOBAL_TABLES",
        """
WITH RECURSIVE owned(rel) AS (
  SELECT 'users'::regclass
  UNION SELECT f.conrelid::regclass FROM pg_constraint f JOIN owned ON f.confrelid = owned.rel
  WHERE f.contype = 'f' AND f.confdeltype = 'c'
)
SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r'
  AND c.oid NOT IN (SELECT rel FROM owned) AND NOT c.relname = ANY (%(global_tables)s)
ORDER BY 1
""",
    ),
    (
        # A key column a foreign key covers inherits its parent's check.
        "{}: text key without a CHECK (an empty string would be a valid key)",
        """
SELECT DISTINCT c.relname || '.' || a.attname FROM pg_constraint k
JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey)
WHERE n.nspname = 'public' AND k.contype IN ('p', 'u') AND a.atttypid = 'text'::regtype
  AND c.relname <> 'alembic_version'
  AND NOT EXISTS (SELECT 1 FROM pg_constraint f
                  WHERE f.conrelid = k.conrelid AND f.contype = 'f' AND a.attnum = ANY (f.conkey))
  AND NOT EXISTS (SELECT 1 FROM pg_constraint ch
                  WHERE ch.conrelid = k.conrelid AND ch.contype = 'c' AND a.attnum = ANY (ch.conkey))
ORDER BY 1
""",
    ),
)
ROLE_SETTINGS = """
SELECT r.rolname, s.setconfig FROM pg_roles r
LEFT JOIN pg_db_role_setting s ON s.setrole = r.oid
  AND s.setdatabase = (SELECT oid FROM pg_database WHERE datname = current_database())
WHERE r.rolname = ANY (%(roles)s)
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
    with psycopg.connect(scratch, autocommit=True) as conn:
        for statement in role_timeout_statements(SCRATCH_DB, _roles(server_url)):
            conn.execute(statement)
    subprocess.run(
        # Under the suite's hermetic settings, so no deployment secret is needed to migrate.
        [sys.executable, "scripts/alembic_offline.py", "upgrade", "head"],
        cwd=API_DIR,
        env={**os.environ, "POSTGRES_URL": scratch, "DATABASE_URL": scratch},
        check=True,
        stdout=sys.stderr,
    )
    return scratch


def pg_index_health(conn: psycopg.Connection[tuple[object, ...]]) -> list[str]:
    """Return the findings of every vendored pg-index-health check, less the exempt ones."""
    problems = []
    for path in sorted(PG_INDEX_HEALTH.glob("*.sql")):
        query = path.read_text().replace(":schema_name_param::text", "'public'::text")
        for row in conn.execute(query).fetchall():
            # Alembic owns alembic_version, so no rule of ours applies to it.
            if row[0] == "alembic_version":
                continue
            finding = f"{path.stem}: {' | '.join(str(field) for field in row)}"
            if not any(
                finding == exempt or finding.startswith(f"{exempt} | ")
                for exempt in PG_INDEX_HEALTH_EXEMPT
            ):
                problems.append(finding)
    return problems


def _login_role(url: str) -> str:
    with psycopg.connect(_with_database(url, "postgres")) as conn:
        (role,) = conn.execute(LOGIN_ROLE).fetchall()
        return str(role[0])


def _roles(server_url: str) -> dict[str, RoleSettings]:
    migration_url = os.environ.get("POSTGRES_MIGRATION_URL") or server_url
    return role_timeouts(_login_role(server_url), _login_role(migration_url))


def check(server_url: str) -> list[str]:
    """Return every violation of the rules and of the role timeouts on the scratch database."""
    with psycopg.connect(_with_database(server_url, SCRATCH_DB)) as conn:
        return violations(conn) + role_timeout_violations(conn, _roles(server_url))


def role_timeout_violations(
    conn: psycopg.Connection[tuple[object, ...]], roles: Mapping[str, RoleSettings]
) -> list[str]:
    """Return each role timeout that sessions of the role in conn's database do not start with."""
    found = {
        str(role): {str(setting) for setting in config or ()}
        for role, config in conn.execute(ROLE_SETTINGS, {"roles": sorted(roles)}).fetchall()
    }
    return [
        f"{role}: sessions do not start with {name} = {value}"
        for role, settings in roles.items()
        for name, value in settings.items()
        if f"{name}={value}" not in found.get(role, set())
    ]


def violations(conn: psycopg.Connection[tuple[object, ...]]) -> list[str]:
    """Return every violation of the rules on the database conn is connected to."""
    params = {"global_tables": sorted(GLOBAL_TABLES), "float_columns": sorted(FLOAT_COLUMNS)}
    problems = [
        message.format(row)
        for message, query in RULES
        for (row,) in conn.execute(query, params if "%(" in query else None).fetchall()
    ]
    problems += pg_index_health(conn)
    tables = conn.execute(TRIGGERS_BY_TABLE).fetchall()
    problems += [
        f"{table}: exempt as native but no such table"
        for table in sorted(NATIVE_TABLES - {table for table, _, _ in tables})
    ]
    for table, triggers, has_updated_at in tables:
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
