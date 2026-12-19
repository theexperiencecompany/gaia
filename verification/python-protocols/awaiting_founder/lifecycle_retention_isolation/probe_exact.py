"""Rule lifecycle.retention_exact: a row exactly at its cutoff is kept, one microsecond older goes.

Run like repro.py. Real: purge_expired against a migrated Postgres, the 30-day processed_webhooks rule.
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

from app.constants.payments import PROCESSED_WEBHOOK_RETENTION
from app.db.retention import purge_expired


async def main() -> int:
    now = datetime.now(UTC)
    cutoff = now - PROCESSED_WEBHOOK_RETENTION
    rows = {
        "at_cutoff": cutoff,
        "just_older": cutoff - timedelta(microseconds=1),
        "just_newer": cutoff + timedelta(microseconds=1),
    }
    async with gated_postgres(Scheduler()) as db:
        for webhook_id, at in rows.items():
            await db.execute(
                "INSERT INTO processed_webhooks (webhook_id, event_type, status, processed_at,"
                " updated_at) VALUES ($1, 'payment.succeeded', 'processed', $2, $2)",
                webhook_id,
                at,
            )
        await purge_expired(now)
        kept = sorted(
            row["webhook_id"] for row in await db.fetch("SELECT webhook_id FROM processed_webhooks")
        )
    print(f"kept after the purge: {kept}")
    holds = kept == ["at_cutoff", "just_newer"]
    print("HOLDS: the cutoff row is kept, the older one goes" if holds else "VIOLATED")
    return 0 if holds else 1


sys.exit(asyncio.run(main()))
