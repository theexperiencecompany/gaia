"""The schema rules hold on the migrated schema, and each one fails on a planted violation.

The pg-index-health checks are tested upstream; the cases here prove they are wired in.
"""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest
from scripts.schema_db import violations
from sqlalchemy.pool import NullPool
from tests.helpers import ensure_migrated_database, worker_database_url

from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import validate_constraints

USERS = (
    "CREATE TABLE users (id text PRIMARY KEY CHECK (id <> ''))",
    "COMMENT ON TABLE users IS 'The accounts.'",
)
# A user-owned table that breaks no rule; each case below changes one thing about it.
OWNED = (
    "CREATE TABLE owned (id text PRIMARY KEY CHECK (id <> ''), "
    "user_id text NOT NULL REFERENCES users ON DELETE CASCADE)",
    "CREATE INDEX ix_owned_user_id ON owned (user_id)",
    "COMMENT ON TABLE owned IS 'A user-owned row.'",
)
# The trigger rules hold only for tables the migrations build, so a planted table breaks them.
TRIGGER_RULES = ("trigger", "exempt as native")


def _sync_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(scheme=parts.scheme.split("+", 1)[0]))


@pytest.fixture
def planted() -> Iterator[psycopg.Connection[tuple[object, ...]]]:
    url = _sync_url(worker_database_url("schemarules"))
    name = urlsplit(url).path.lstrip("/")
    admin_url = urlunsplit(urlsplit(url)._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(url, autocommit=True) as conn:
        for statement in USERS:
            conn.execute(statement)
        yield conn


def _rule_violations(conn: psycopg.Connection[tuple[object, ...]]) -> list[str]:
    return [v for v in violations(conn) if not any(rule in v for rule in TRIGGER_RULES)]


async def test_the_migrated_schema_breaks_no_rule() -> None:
    url = worker_database_url("pgrepo")
    await ensure_migrated_database(url)
    engine = create_postgres_engine(url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(validate_constraints)
    await engine.dispose()
    with psycopg.connect(_sync_url(url)) as conn:
        assert violations(conn) == []


def test_a_table_breaking_no_rule_reports_nothing(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    for statement in OWNED:
        planted.execute(statement)
    assert _rule_violations(planted) == []


@pytest.mark.parametrize(
    ("statements", "expected"),
    [
        pytest.param(
            ("CREATE TABLE loose (x int)",), "tables_without_primary_key: loose", id="primary-key"
        ),
        pytest.param(
            (*OWNED, "ALTER TABLE owned ADD COLUMN doc jsonb"),
            "owned.doc: JSONB column without a comment",
            id="jsonb-comment",
        ),
        pytest.param(
            (OWNED[0], OWNED[2]),
            "foreign_keys_without_index: owned | owned_user_id_fkey",
            id="fk-index",
        ),
        pytest.param(
            (
                "CREATE TABLE owned (id text PRIMARY KEY CHECK (id <> ''), "
                "user_id text NOT NULL REFERENCES users)",
                *OWNED[1:],
            ),
            "owned owned_user_id_fkey: foreign key without a chosen ON DELETE",
            id="fk-on-delete",
        ),
        pytest.param(
            (*OWNED, "ALTER TABLE owned ADD COLUMN name varchar(20)"),
            "columns_with_fixed_length_varchar: owned",
            id="varchar",
        ),
        pytest.param(
            (*OWNED, "ALTER TABLE owned ADD COLUMN at timestamp"),
            "columns_with_timestamp_or_timetz_type: owned",
            id="timestamp",
        ),
        pytest.param(
            (*OWNED, "ALTER TABLE owned ADD COLUMN doc json"),
            "columns_with_json_type: owned",
            id="json",
        ),
        pytest.param(
            (
                "CREATE TABLE counted (id serial PRIMARY KEY, "
                "user_id text NOT NULL REFERENCES users ON DELETE CASCADE)",
                "CREATE INDEX ix_counted_user_id ON counted (user_id)",
                "COMMENT ON TABLE counted IS 'Counted.'",
            ),
            "primary_keys_with_serial_types: counted",
            id="serial",
        ),
        pytest.param(
            (*OWNED, "ALTER TABLE owned ADD COLUMN cost double precision"),
            "owned.cost: float column",
            id="float",
        ),
        pytest.param(
            (
                *OWNED,
                "ALTER TABLE owned ADD COLUMN slug text NOT NULL CHECK (slug <> '')",
                "CREATE UNIQUE INDEX uq_owned_user_slug ON owned (user_id, slug)",
            ),
            "ix_owned_user_id (prefix of uq_owned_user_slug): redundant",
            id="prefix-index",
        ),
        pytest.param(
            ("CREATE TABLE stray (id text PRIMARY KEY CHECK (id <> ''))",),
            "stray: not reached from users",
            id="account-deletion",
        ),
        pytest.param(
            (
                "CREATE TABLE owned (id text PRIMARY KEY, "
                "user_id text NOT NULL REFERENCES users ON DELETE CASCADE)",
                *OWNED[1:],
            ),
            "owned.id: text key without a CHECK",
            id="text-key",
        ),
    ],
)
def test_each_rule_reports_its_planted_violation(
    planted: psycopg.Connection[tuple[object, ...]],
    statements: tuple[str, ...],
    expected: str,
) -> None:
    for statement in statements:
        planted.execute(statement)
    assert [v for v in _rule_violations(planted) if v.startswith(expected)] != [], _rule_violations(
        planted
    )
