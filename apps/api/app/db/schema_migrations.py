"""Run the Alembic migrations that own the Postgres schema, or check a database is not behind them."""

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, text

from app.constants.log_tags import LogTag
from shared.py.wide_events import log

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
#: The env.py key a caller that already holds a connection passes it under.
CONNECTION_ATTRIBUTE = "connection"


def alembic_config() -> Config:
    """Return the Alembic config the app runs with: the migrations shipped beside this module."""
    config = Config()
    # pragma: no mutate start — configparser lowercases option names, so any case is one key
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # pragma: no mutate end
    return config


def upgrade_to_head(connection: Connection) -> None:
    """Apply every pending revision on connection, inside the caller's transaction."""
    config = alembic_config()
    config.attributes[CONNECTION_ATTRIBUTE] = connection
    command.upgrade(config, "head")


NOT_VALID_CONSTRAINTS = text(
    "SELECT conrelid::regclass::text, quote_ident(conname),"
    " format('ALTER TABLE %s VALIDATE CONSTRAINT %I', conrelid::regclass, conname)"
    " FROM pg_constraint"
    " WHERE NOT convalidated AND connamespace = 'public'::regnamespace ORDER BY 1, 2"
)


@dataclass(frozen=True)
class NotValidConstraint:
    """A key a migration added NOT VALID, with the statement Postgres quoted to validate it."""

    table: str
    name: str
    validate_statement: str


def not_valid_constraints(connection: Connection) -> list[NotValidConstraint]:
    """Return each constraint a migration added NOT VALID that no one has validated yet."""
    return [
        NotValidConstraint(str(table), str(name), str(statement))
        for table, name, statement in connection.execute(NOT_VALID_CONSTRAINTS)
    ]


def validate_constraints(connection: Connection) -> list[str]:
    """Validate every NOT VALID constraint, a no-op once none is left; return "table constraint" names.

    Migrations add a key NOT VALID when rows written before it may name a parent the data copy
    has not loaded yet, so every new write is checked and the old rows are checked here, once.
    """
    pending = not_valid_constraints(connection)
    for constraint in pending:
        connection.exec_driver_sql(constraint.validate_statement)
    return [f"{constraint.table} {constraint.name}" for constraint in pending]


class SchemaBehindError(RuntimeError):
    """The database lacks a revision this code needs; the release step has not run."""


def require_schema_not_behind(connection: Connection) -> None:
    """Raise SchemaBehindError when connection's database lacks a revision this code needs.

    A revision this code does not know comes from a newer release, whose migrations run while the
    previous one still serves. That one must boot too: it is what a rollback starts.
    """
    scripts = ScriptDirectory.from_config(alembic_config())
    heads = set(scripts.get_heads())
    current = set(MigrationContext.configure(connection).get_current_heads())
    if current == heads:
        return
    known = {script.revision for script in scripts.walk_revisions()}
    if current and not current & known:
        log.warning(
            f"{LogTag.STARTUP} The database is ahead of this code: a newer release migrated it",
            database_revisions=sorted(current),
            code_revisions=sorted(heads),
        )
        return
    raise SchemaBehindError(
        f"The database is at revision {sorted(current) or 'none'} but this code needs "
        f"{sorted(heads)}. Run the release step first: "
        "`uv run python -m scripts.post_deploy --apply` (or `mise db:upgrade` for the schema alone)."
    )
