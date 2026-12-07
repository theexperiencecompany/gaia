"""Run the Alembic migrations that own the Postgres schema, or check a database is at their head."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
#: The env.py key a caller that already holds a connection passes it under.
CONNECTION_ATTRIBUTE = "connection"


def alembic_config() -> Config:
    """Return the Alembic config the app runs with: the migrations shipped beside this module."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return config


def upgrade_to_head(connection: Connection) -> None:
    """Apply every pending revision on connection, inside the caller's transaction."""
    config = alembic_config()
    config.attributes[CONNECTION_ATTRIBUTE] = connection
    command.upgrade(config, "head")


class SchemaBehindError(RuntimeError):
    """The database is not at the revision this code needs; the release step has not run."""


def require_schema_at_head(connection: Connection) -> None:
    """Raise SchemaBehindError unless connection's database is at this code's head revision."""
    heads = set(ScriptDirectory.from_config(alembic_config()).get_heads())
    current = set(MigrationContext.configure(connection).get_current_heads())
    if current != heads:
        raise SchemaBehindError(
            f"The database is at revision {sorted(current) or 'none'} but this code needs "
            f"{sorted(heads)}. Run the release step first: "
            "`uv run python -m scripts.post_deploy --apply` (or `mise db:upgrade` for the schema alone)."
        )
