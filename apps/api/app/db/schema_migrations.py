"""Run the Alembic migrations that own the Postgres schema, from the app or the CLI."""

from pathlib import Path

from alembic import command
from alembic.config import Config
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
