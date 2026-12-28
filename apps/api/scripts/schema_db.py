"""Build the scratch Postgres database the schema gates read, and check what tbls cannot.

`fresh` drops and recreates the scratch database beside POSTGRES_URL's (its name plus
_schema), migrates it to head with the app's Alembic migrations, and prints its DSN (tbls
lints and draws it). `check` asserts, on that database, the rules no linter knows (RULES, one
query each, plus the updated_at, rollback and timeline triggers) and each role's session timeouts, which
`fresh` sets as the release step does. `splinter` runs the vendored Supabase lints on it and
`plpgsql-check` statically checks every PL/pgSQL function, each trigger against every table it
fires on. Each rule names a class of mistake, not a known instance, so it holds for every
table added later.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import LiteralString
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.rows import TupleRow
from sqlalchemy import Table, create_engine, make_url
from sqlalchemy.pool import NullPool

API_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIR))

import tests.offline_env  # noqa: F401 -- must run before any app import

from app.constants.db import RETIRED_TABLES
from app.db.role_timeouts import LOGIN_ROLE, RoleSettings, role_timeout_statements, role_timeouts
from app.db.schema_migrations import validate_constraints
from app.db.tables import Base
from app.db.tables.account_deletions import AccountDeletionRow
from app.db.tables.broadcasts import AudienceRow, BroadcastRecipientRow, BroadcastRow
from app.db.tables.connected_apps import (
    ConnectedAppClientRow,
    ConnectedAppCredentialRow,
    ConnectedAppGrantRow,
)
from app.db.tables.deleted_accounts import DeletedAccountSummaryRow
from app.db.tables.outbox import OutboxRow
from app.db.tables.product_totals import DailyProductTotalRow
from app.db.tables.release import UpgradeStepRow
from app.db.tables.timeline import TimelineEntryRow
from app.db.timeline_rules import TIMELINE_TRIGGER, timeline_ddl

LOCAL_SERVER = "postgresql://postgres:postgres@localhost:5432/gaia"  # pragma: allowlist secret
#: Tables Alembic owns that never lived in Mongo, so they carry no rollback change log.
NATIVE_TABLES = frozenset(
    {
        "alembic_version",
        "row_changes",
        "deploy_steps",
        UpgradeStepRow.__tablename__,
        # A log of what happened, not data anything reads back; a rollback starts a new one.
        TimelineEntryRow.__tablename__,
        # Pending effects are sends, not user data; a rollback drops what has not run.
        OutboxRow.__tablename__,
        ConnectedAppGrantRow.__tablename__,
        ConnectedAppCredentialRow.__tablename__,
        ConnectedAppClientRow.__tablename__,
        "mcp_credentials",
        "bridge_devices",
        "bridge_device_mcp_servers",
        "memories",
        "memory_entities",
        "memory_entity_links",
        "memory_evidence",
        "memory_graph_edges",
        "memory_episodes",
        "memory_documents",
        # Embeddings: rebuilt from their source rows by the vector catch-up, never exported back.
        "memory_embeddings",
        "memory_episode_embeddings",
        "memory_episode_entries",
        # Chat-set brief rules, added after the move to Postgres.
        "brief_app_preferences",
        "memory_chats",
        "memory_forgotten_exchanges",
        "memory_passages",
        "mobile_devices",
        # What someone's GAIA wears, added after the move to Postgres.
        "user_mascots",
        AccountDeletionRow.__tablename__,
        DeletedAccountSummaryRow.__tablename__,
        DailyProductTotalRow.__tablename__,
        "user_why_left",
        AudienceRow.__tablename__,
        BroadcastRow.__tablename__,
        BroadcastRecipientRow.__tablename__,
        "todo_embeddings",
        "canvas_embeddings",
        "document_embeddings",
        "catalog_embeddings",
        "public_integration_embeddings",
    }
)
#: Alembic's own table, and the ones waiting to be dropped: no rule of ours applies to them.
UNRULED_TABLES = RETIRED_TABLES | {"alembic_version"}
ROLLBACK_TRIGGER = "rollback_log_change"
TOUCH_TRIGGER = "touch_updated_at"

#: Tables no user owns, so they are not reached from users by a cascading key.
GLOBAL_TABLES = frozenset(
    {
        "alembic_version",
        "deploy_steps",
        UpgradeStepRow.__tablename__,
        "row_changes",
        # Catalogs and caches shared by every user.
        ConnectedAppClientRow.__tablename__,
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
        # What outlives an erased account, naming nobody: its anonymous row, and each day's counts.
        DeletedAccountSummaryRow.__tablename__,
        DailyProductTotalRow.__tablename__,
        # Written by the founders, for many people; who gets one is a row of each person's own.
        AudienceRow.__tablename__,
        BroadcastRow.__tablename__,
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
_NO_DELIVERY_PLAN = "NULL is a brief with no delivery plan; the delivery_whole CHECK ties it to the plan's other members"
#: pg-index-health findings that are deliberate, each as it prints up to its volatile part (an
#: index size), with the reason.
PG_INDEX_HEALTH_EXEMPT: dict[str, str] = {
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_push": _NO_DELIVERY_PLAN,
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_settlement_asked_goal": _NO_DELIVERY_PLAN,
    "columns_with_nullable_boolean: briefings | False | boolean | delivery_settlement_winds_down": _NO_DELIVERY_PLAN,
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
    "unique_indexes_with_nullable_columns: subscriptions | "
    "subscriptions_apple_original_transaction_id_key": (
        "NULL is a subscription Dodo sold, and many of them must not collide; the one_seller CHECK sets one id"
    ),
    "unique_indexes_with_nullable_columns: subscriptions | subscriptions_dodo_subscription_id_key": (
        "NULL is a subscription Apple sold, and many of them must not collide; the one_seller CHECK sets one id"
    ),
    "unique_indexes_with_nullable_columns: todos | ix_todos_user_id_external_ref_open": (
        "The partial index's rows have an external_ref_id, and the external_ref_whole CHECK sets the source too"
    ),
    "unique_indexes_with_nullable_columns: workflows | workflows_id_user_id_key": (
        "id is the primary key, so the pair is unique whatever user_id holds; it only gives owned references a target"
    ),
}
SPLINTER = Path(__file__).resolve().parent / "splinter"
#: Each vendored lint is a `create view lint."<id>" as <select>`; the gate runs the select.
SPLINTER_VIEW = re.compile(r'^\s*create view lint\."[^"]+" as\s*', re.IGNORECASE)
#: Splinter writes a backslash-escaped backtick around names in its details; the report drops it.
SPLINTER_QUOTE = "\\`"
#: Splinter findings that are deliberate, each as it prints, with the reason.
SPLINTER_EXEMPT: dict[str, str] = {
    "extension_in_public (WARN): Extension vector is installed in the public schema. "
    "Move it to another schema.": (
        "The lint guards Supabase's Data API, which serves public; nothing serves ours. Moving vector "
        "makes every <=> and vector(n) resolve through each role's search_path instead"
    ),
}

#: The schema plpgsql_check's own functions are installed in, so no gate reads them as ours.
PLPGSQL_CHECK_SCHEMA = "plpgsql_check"
#: Each PL/pgSQL function of ours, once per table it fires on when it is a trigger's (relation 0
#: for the rest, and for a trigger function no table fires).
PLPGSQL_TARGETS = """
SELECT p.oid, p.proname, p.prorettype = 'trigger'::regtype,
  coalesce(t.tgrelid, 0), coalesce(t.tgrelid::regclass::text, '')
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
JOIN pg_language l ON l.oid = p.prolang
LEFT JOIN (SELECT DISTINCT tgfoid, tgrelid FROM pg_trigger WHERE NOT tgisinternal) t
  ON t.tgfoid = p.oid
WHERE n.nspname = 'public' AND l.lanname = 'plpgsql'
ORDER BY 2, 5
"""
#: plpgsql_check's findings for one function, on one table when it is a trigger's.
PLPGSQL_CHECK = """
SELECT level, lineno, message, detail FROM plpgsql_check.plpgsql_check_function_tb(
  %(function)s, %(relation)s, extra_warnings => false)
"""

# Each rule is one query whose rows are violations, and the message each row prints with.
RULES: tuple[tuple[str, LiteralString], ...] = (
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


SCHEMA_FP_PREFIX = "gaia_schema_fp="


def _schema_fingerprint() -> str:
    """Hash every migration file and table/role helper that shapes the scratch database."""
    digest = hashlib.sha256()
    migrations_dir = API_DIR / "app" / "db" / "migrations"
    tables_dir = API_DIR / "app" / "db" / "tables"
    tracked = (
        sorted(p for p in migrations_dir.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        + sorted(p for p in tables_dir.rglob("*.py") if "__pycache__" not in p.parts)
        + [
            API_DIR / "app" / "db" / "role_timeouts.py",
            API_DIR / "app" / "db" / "schema_migrations.py",
        ]
    )
    for path in tracked:
        digest.update(path.relative_to(API_DIR).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:24]


def _with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    scheme = parts.scheme.split("+", 1)[0]
    return urlunsplit(parts._replace(scheme=scheme, path=f"/{database}"))


def scratch_database(server_url: str) -> str:
    """Name the scratch database after POSTGRES_URL's, which test-services drops with its lane."""
    return f"{urlsplit(server_url).path.lstrip('/')}_schema"


def fresh(server_url: str) -> str:
    """Recreate the scratch database, migrate and validate it as a release does, and return its DSN."""
    name = scratch_database(server_url)
    with psycopg.connect(_with_database(server_url, "postgres"), autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    scratch = _with_database(server_url, name)
    with psycopg.connect(scratch, autocommit=True) as conn:
        for statement in role_timeout_statements(name, _roles(server_url)):
            conn.execute(statement.encode())
    subprocess.run(
        # Under the suite's hermetic settings, so no deployment secret is needed to migrate.
        [sys.executable, "scripts/alembic_offline.py", "upgrade", "head"],
        cwd=API_DIR,
        env={**os.environ, "POSTGRES_URL": scratch, "DATABASE_URL": scratch},
        check=True,
        stdout=sys.stderr,
    )
    engine = create_engine(
        make_url(scratch).set(drivername="postgresql+psycopg"), poolclass=NullPool
    )
    with engine.begin() as connection:
        validate_constraints(connection)
    engine.dispose()
    marker = f"{SCHEMA_FP_PREFIX}{_schema_fingerprint()}"
    with psycopg.connect(_with_database(server_url, "postgres"), autocommit=True) as conn:
        conn.execute(
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(name), sql.Literal(marker)
            )
        )
    return scratch


def ensure(server_url: str) -> str:
    """Reuse the scratch database if its schema fingerprint still matches; otherwise migrate fresh."""
    name = scratch_database(server_url)
    expected = f"{SCHEMA_FP_PREFIX}{_schema_fingerprint()}"
    with psycopg.connect(_with_database(server_url, "postgres"), autocommit=True) as conn:
        row = conn.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s",
            (name,),
        ).fetchone()
    if row is not None and row[0] == expected:
        scratch = _with_database(server_url, name)
        with psycopg.connect(scratch, autocommit=True) as conn:
            has_plpgsql = conn.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname = %s",
                (PLPGSQL_CHECK_SCHEMA,),
            ).fetchone()
        if has_plpgsql is None:
            return scratch
    return fresh(server_url)


def pg_index_health(conn: psycopg.Connection[TupleRow]) -> list[str]:
    """Return the findings of every vendored pg-index-health check, less the exempt ones."""
    problems: list[str] = []
    for path in sorted(PG_INDEX_HEALTH.glob("*.sql")):
        query = path.read_text().replace(":schema_name_param::text", "'public'::text")
        for row in conn.execute(query.encode()).fetchall():
            if row[0] in UNRULED_TABLES:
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
    with psycopg.connect(_with_database(server_url, scratch_database(server_url))) as conn:
        return (
            violations(conn)
            + timeline_drift(conn)
            + role_timeout_violations(conn, _roles(server_url))
        )


def splinter(conn: psycopg.Connection[TupleRow]) -> list[str]:
    """Return the findings of every vendored splinter lint, less the exempt ones."""
    problems = []
    for path in sorted(SPLINTER.glob("*.sql")):
        query = SPLINTER_VIEW.sub("", path.read_text()).rstrip().removesuffix(";")
        for name, level, detail in conn.execute(
            f"SELECT name, level, detail FROM ({query}) AS lint ORDER BY detail".encode()  # noqa: S608 -- a vendored file, not input
        ).fetchall():
            finding = f"{name} ({level}): {str(detail).replace(SPLINTER_QUOTE, '')}"
            if finding not in SPLINTER_EXEMPT:
                problems.append(finding)
    return problems


def plpgsql_check(conn: psycopg.Connection[TupleRow]) -> list[str]:
    """Return plpgsql_check's errors and warnings for every PL/pgSQL function, triggers per table."""
    conn.execute(f"CREATE SCHEMA IF NOT EXISTS {PLPGSQL_CHECK_SCHEMA}")
    conn.execute(f"CREATE EXTENSION IF NOT EXISTS plpgsql_check SCHEMA {PLPGSQL_CHECK_SCHEMA}")
    try:
        problems: list[str] = []
        for function, name, is_trigger, relation, table in conn.execute(PLPGSQL_TARGETS).fetchall():
            if is_trigger and not relation:
                problems.append(
                    f"{name}: a trigger function no table fires, so nothing checks its body"
                )
                continue
            target = f"{name} on {table}" if is_trigger else str(name)
            problems += [
                f"{target}: {level} at line {lineno}: {message}"
                + (f" ({detail})" if detail else "")
                for level, lineno, message, detail in conn.execute(
                    PLPGSQL_CHECK, {"function": function, "relation": relation}
                ).fetchall()
            ]
        return problems
    finally:
        # Leave the scratch DB spotless so splinter/tbls can reuse it without seeing plpgsql_check.
        conn.execute(f"DROP SCHEMA IF EXISTS {PLPGSQL_CHECK_SCHEMA} CASCADE")


def role_timeout_violations(
    conn: psycopg.Connection[TupleRow], roles: Mapping[str, RoleSettings]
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


def violations(conn: psycopg.Connection[TupleRow]) -> list[str]:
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
        if table in UNRULED_TABLES:
            continue
        present = set(triggers or ())
        if has_updated_at and TOUCH_TRIGGER not in present:
            problems.append(f"{table}: updated_at without the {TOUCH_TRIGGER} trigger")
        if table not in NATIVE_TABLES and ROLLBACK_TRIGGER not in present:
            problems.append(f"{table}: missing the {ROLLBACK_TRIGGER} trigger")
    return problems


#: The trigger's own definition, as Postgres prints it back.
TIMELINE_TRIGGER_DEFS = """
SELECT c.relname, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
WHERE t.tgname = %(trigger)s AND NOT t.tgisinternal
"""


def timeline_drift(conn: psycopg.Connection[TupleRow]) -> list[str]:
    """Return each table whose timeline trigger is not the one its class declares, with the DDL to migrate.

    Both sides are read back from Postgres: the declared triggers are created in a transaction
    that is rolled back, so how Postgres prints one never reads as a difference.
    """
    params = {"trigger": TIMELINE_TRIGGER}
    existing = {table for table, _, _ in conn.execute(TRIGGERS_BY_TABLE).fetchall()}
    declared = {
        mapper.local_table.name: ddl
        for mapper in Base.registry.mappers
        if isinstance(mapper.local_table, Table)
        and mapper.local_table.name in existing
        and (ddl := timeline_ddl(mapper.local_table.name, mapper.class_.timeline)) is not None
    }
    live = dict(conn.execute(TIMELINE_TRIGGER_DEFS, params).fetchall())
    drop = f"DROP TRIGGER {TIMELINE_TRIGGER} ON "
    with conn.transaction(force_rollback=True):
        for table in live:
            conn.execute((drop + table).encode())
        for ddl in declared.values():
            conn.execute(ddl.encode())
        wanted = dict(conn.execute(TIMELINE_TRIGGER_DEFS, params).fetchall())
    problems = []
    for table in sorted(live.keys() | wanted.keys()):
        if live.get(table) == wanted.get(table):
            continue
        steps = [f"{drop}{table}"] if table in live else []
        steps += [declared[table]] if table in declared else []
        problems.append(
            f"{table}: its timeline trigger is not what its class declares; migrate with op.execute:\n"
            + "\n".join(steps)
        )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "command", choices=("fresh", "ensure", "check", "splinter", "plpgsql-check")
    )
    parser.add_argument(
        "--ensure",
        action="store_true",
        help="ensure the scratch database is migrated to head before running the check",
    )
    args = parser.parse_args()
    server_url = os.environ.get("POSTGRES_URL") or LOCAL_SERVER
    if args.command == "fresh":
        print(fresh(server_url))
        return 0
    if args.command == "ensure":
        print(ensure(server_url))
        return 0
    if args.ensure:
        ensure(server_url)
    if args.command == "check":
        problems = check(server_url)
    else:
        lint = splinter if args.command == "splinter" else plpgsql_check
        with psycopg.connect(
            _with_database(server_url, scratch_database(server_url)), autocommit=True
        ) as conn:
            problems = lint(conn)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
