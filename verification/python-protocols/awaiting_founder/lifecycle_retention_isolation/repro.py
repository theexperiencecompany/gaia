"""One table whose purge fails stops the purge of every table after it: expired rows are left.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/lifecycle_retention_isolation/repro.py
Real: purge_expired and its RETENTIONS against a migrated Postgres. The failure is a real one: the
first rule's table (bot_sessions) is renamed away, so its DELETE fails with UndefinedTableError.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[2]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from harness.interleave import Scheduler
from harness.postgres import gated_postgres

from app.db.retention import purge_expired


async def main() -> int:
    now = datetime.now(UTC)
    async with gated_postgres(Scheduler()) as db:
        await db.execute(
            "INSERT INTO processed_webhooks (webhook_id, event_type, status, processed_at,"
            " updated_at) VALUES ('wh_old', 'payment.succeeded', 'processed', $1, $1)",
            now - timedelta(days=40),
        )
        await db.execute("ALTER TABLE bot_sessions RENAME TO bot_sessions_away")
        try:
            print(f"purge_expired returned {await purge_expired(now)}")
        except Exception as error:
            print(f"purge_expired raised {type(error).__name__}: {str(error)[:80]}")
        finally:
            await db.execute("ALTER TABLE bot_sessions_away RENAME TO bot_sessions")
        left = [
            row["webhook_id"] for row in await db.fetch("SELECT webhook_id FROM processed_webhooks")
        ]
    print(f"processed_webhooks rows left (one is 40 days old, retention is 30): {left}")
    print(
        "REPRODUCED: a failing rule stopped the purge of the later tables"
        if left
        else "not reproduced"
    )
    return 0 if left else 1


sys.exit(asyncio.run(main()))
