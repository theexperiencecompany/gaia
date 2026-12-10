"""Bring Alembic's schema and LangGraph's tables to this release, and nothing else.

The release step (scripts/post_deploy.py) runs it before its data steps. A self-host upgrade
runs it alone before its data upgrade steps (packages/cli/src/upgrades), so the release's
data steps run on the next start, once that data is in.

    cd apps/api && uv run python -m scripts.migrate_schema
"""

import asyncio

from sqlalchemy.pool import NullPool

from app.agents.core.graph_builder.checkpointer_manager import migrate_langgraph_tables
from app.config.settings import settings
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import upgrade_to_head


async def migrate_schema(url: str | None = None) -> None:
    """Bring Alembic's schema and LangGraph's tables to this release before any step or server reads them.

    Without url, the app's migrator database; the cutover catch-up passes its scratch database.
    """
    migrator = url or settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL
    engine = create_postgres_engine(migrator, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(upgrade_to_head)
    finally:
        await engine.dispose()
    await migrate_langgraph_tables(migrator)


if __name__ == "__main__":
    asyncio.run(migrate_schema())
