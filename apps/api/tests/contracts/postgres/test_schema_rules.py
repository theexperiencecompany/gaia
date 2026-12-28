"""The schema rules hold on the migrated schema, and each one fails on a planted violation.

The pg-index-health, splinter and plpgsql_check checks are tested upstream; the cases here
prove they are wired in.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit, urlunsplit

from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
import psycopg
from psycopg import sql
import pytest
from scripts.schema_db import plpgsql_check, splinter, timeline_drift, violations
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool
from tests.helpers import database_at_revision, worker_database_url

from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import alembic_config, upgrade_to_head, validate_constraints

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
        admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
        )
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(url, autocommit=True) as conn:
        for statement in USERS:
            conn.execute(statement)
        yield conn


def _rule_violations(conn: psycopg.Connection[tuple[object, ...]]) -> list[str]:
    return [v for v in violations(conn) if not any(rule in v for rule in TRIGGER_RULES)]


@pytest.fixture
async def migrated_url() -> AsyncIterator[str]:
    """Yield a database only the app's migrations wrote: LangGraph's own tables follow no rule here."""
    async with database_at_revision("schemamigrated", "head") as url:
        yield url


async def test_the_migrated_schema_breaks_no_rule(migrated_url: str) -> None:
    engine = create_postgres_engine(migrated_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(validate_constraints)
    await engine.dispose()
    with psycopg.connect(_sync_url(migrated_url)) as conn:
        assert violations(conn) == []
        assert timeline_drift(conn) == []
        assert splinter(conn) == []


async def test_every_migrated_plpgsql_function_passes_plpgsql_check(migrated_url: str) -> None:
    with psycopg.connect(_sync_url(migrated_url), autocommit=True) as conn:
        assert plpgsql_check(conn) == []


async def test_a_timeline_trigger_its_class_no_longer_declares_is_reported_with_the_fix(
    migrated_url: str,
) -> None:
    with psycopg.connect(_sync_url(migrated_url), autocommit=True) as conn:
        conn.execute("DROP TRIGGER timeline ON reminders")
        conn.execute("DROP TRIGGER timeline ON workflows")
        problems = timeline_drift(conn)
    assert [problem.split(":")[0] for problem in problems] == ["reminders", "workflows"]
    assert "CREATE TRIGGER timeline AFTER" in problems[0]


def test_splinter_reports_a_function_whose_search_path_a_caller_can_change(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute("CREATE FUNCTION loose_path() RETURNS int LANGUAGE sql AS 'SELECT 1'")
    assert (
        "function_search_path_mutable (WARN): Function public.loose_path has a role mutable search_path"
        in splinter(planted)
    )


def test_plpgsql_check_reports_a_trigger_reading_a_column_its_table_lacks(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute(
        "CREATE FUNCTION stamp() RETURNS trigger LANGUAGE plpgsql SET search_path = public "
        "AS $$ BEGIN NEW.stamped_at := now(); RETURN NEW; END $$"
    )
    planted.execute(
        "CREATE TRIGGER stamp BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION stamp()"
    )

    [finding] = plpgsql_check(planted)

    assert finding.startswith("stamp on users: error at line 1:"), finding
    assert "stamped_at" in finding


def test_plpgsql_check_reports_a_trigger_function_no_table_fires(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute(
        "CREATE FUNCTION orphan() RETURNS trigger LANGUAGE plpgsql SET search_path = public "
        "AS $$ BEGIN RETURN NEW; END $$"
    )

    assert plpgsql_check(planted) == [
        "orphan: a trigger function no table fires, so nothing checks its body"
    ]


def test_plpgsql_check_passes_a_trigger_that_fits_its_table(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute("ALTER TABLE users ADD COLUMN stamped_at timestamptz")
    planted.execute(
        "CREATE FUNCTION stamp() RETURNS trigger LANGUAGE plpgsql SET search_path = public "
        "AS $$ BEGIN NEW.stamped_at := now(); RETURN NEW; END $$"
    )
    planted.execute(
        "CREATE TRIGGER stamp BEFORE UPDATE ON users FOR EACH ROW EXECUTE FUNCTION stamp()"
    )

    assert plpgsql_check(planted) == []


def test_a_table_breaking_no_rule_reports_nothing(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    for statement in OWNED:
        planted.execute(statement.encode())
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
        planted.execute(statement.encode())
    assert [v for v in _rule_violations(planted) if v.startswith(expected)] != [], _rule_violations(
        planted
    )


def _planted_engine() -> Engine:
    url = urlsplit(_sync_url(worker_database_url("schemarules")))
    return create_engine(urlunsplit(url._replace(scheme="postgresql+psycopg")), poolclass=NullPool)


def test_upgrade_to_head_brings_an_empty_database_to_the_head_revision(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute("DROP TABLE users")
    engine = _planted_engine()
    with engine.begin() as connection:
        upgrade_to_head(connection)
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    engine.dispose()
    assert current == ScriptDirectory.from_config(alembic_config()).get_current_head()


def test_a_key_added_not_valid_is_validated_and_named(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute("CREATE TABLE owned (id text PRIMARY KEY, user_id text NOT NULL)")
    planted.execute("INSERT INTO users VALUES ('u1')")
    planted.execute("INSERT INTO owned VALUES ('o1', 'u1')")
    planted.execute(
        'ALTER TABLE owned ADD CONSTRAINT "Owner Key" FOREIGN KEY (user_id) REFERENCES users NOT VALID'
    )
    engine = _planted_engine()
    with engine.begin() as connection:
        validated = validate_constraints(connection)
    engine.dispose()

    assert validated == ['owned "Owner Key"']
    assert planted.execute("SELECT bool_and(convalidated) FROM pg_constraint").fetchone() == (True,)


def test_a_key_its_old_rows_break_fails_validation(
    planted: psycopg.Connection[tuple[object, ...]],
) -> None:
    planted.execute("CREATE TABLE owned (id text PRIMARY KEY, user_id text NOT NULL)")
    planted.execute("INSERT INTO owned VALUES ('o1', 'nobody')")
    planted.execute(
        "ALTER TABLE owned ADD CONSTRAINT owner_key FOREIGN KEY (user_id) REFERENCES users NOT VALID"
    )
    engine = _planted_engine()
    with pytest.raises(IntegrityError), engine.begin() as connection:
        validate_constraints(connection)
    engine.dispose()
