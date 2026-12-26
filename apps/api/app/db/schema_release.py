"""Bring Alembic's schema and LangGraph's tables to this release, and nothing else.

The release step (scripts/post_deploy.py) runs it before its data steps, a self-host upgrade runs
it alone (scripts/migrate_schema.py), and the cutover's native catch-up runs it on its scratch.
"""

from sqlalchemy import Connection, text
from sqlalchemy.pool import NullPool

from app.agents.core.graph_builder.checkpointer_manager import migrate_langgraph_tables
from app.config.settings import settings
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import upgrade_to_head
from app.db.tables import metadata

REQUIRED_COLUMNS = text(
    "SELECT table_name, column_name FROM information_schema.columns"
    " WHERE table_schema = 'public' AND is_nullable = 'NO' AND column_default IS NULL"
    " AND is_identity = 'NO' AND is_generated = 'NEVER' ORDER BY 1, 2"
)


class UnknownRequiredColumnError(RuntimeError):
    """The database demands a value for a column this code does not know, so inserts there fail."""


def require_no_unknown_required_columns(connection: Connection) -> None:
    """Raise UnknownRequiredColumnError when a table this code writes requires a column it never sets.

    A database created before Alembic can carry columns the baseline never had. Building
    from the migrations cannot show that, so the release checks the live database.
    """
    unknown = [
        f"{table}.{column}"
        for table, column in connection.execute(REQUIRED_COLUMNS)
        if table in metadata.tables and column not in metadata.tables[table].columns
    ]
    if unknown:
        raise UnknownRequiredColumnError(
            f"The database requires {unknown}, which this code never writes, so every insert "
            "into those tables would fail. Add a migration that drops each column or its NOT NULL."
        )


async def migrate_schema(url: str | None = None) -> None:
    """Bring Alembic's schema and LangGraph's tables to this release before any step or server reads them.

    Without url, the app's migrator database; the cutover catch-up passes its scratch database.
    """
    migrator = url or settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL
    # one connection, disposed below, so the pool class changes nothing observable
    engine = create_postgres_engine(migrator, poolclass=NullPool)  # pragma: no mutate
    try:
        async with engine.begin() as connection:
            await connection.run_sync(upgrade_to_head)
            await connection.run_sync(require_no_unknown_required_columns)
    finally:
        await engine.dispose()
    await migrate_langgraph_tables(migrator)
