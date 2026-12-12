"""Bring Alembic's schema and LangGraph's tables to this release, and nothing else.

A self-host upgrade runs it alone before its data upgrade steps (packages/cli/src/upgrades), so
the release's data steps run on the next start, once that data is in.

    cd apps/api && uv run python -m scripts.migrate_schema
"""

import asyncio

from app.db.schema_release import migrate_schema

if __name__ == "__main__":
    asyncio.run(migrate_schema())
