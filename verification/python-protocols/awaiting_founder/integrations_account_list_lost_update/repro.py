"""A connect that lands while an expiry is between its read and its write is erased by the expiry.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/integrations_account_list_lost_update/repro.py
Real: record_connected_account, expire_account, the repository and a migrated Postgres. The two
are paused at their Postgres statements by the verification harness to land the connect between
the expiry's read and its write, the order two webhook deliveries or a webhook and a tool call give.
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[2]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from harness.interleave import Scheduler
from harness.postgres import gated_postgres

from app.config.oauth_config import get_integration_by_id
from app.services.integrations import integration_account_lifecycle as lifecycle
from app.services.integrations.integration_expiry import expire_account
from shared.py.ids import new_object_id

IDENTITIES = {"ca_one": {"email": "one@example.com"}, "ca_two": {"email": "two@example.com"}}


async def identity(_user: str, _integration: object, connected_account_id: str) -> dict[str, str]:
    return IDENTITIES[connected_account_id]


async def run_to_end(scheduler: Scheduler, actor: str) -> None:
    while (at := scheduler.at(actor)) != "finished":
        await scheduler.step(actor, at)


async def main() -> int:
    user_id = new_object_id()
    integration = get_integration_by_id("gmail")
    assert integration is not None
    scheduler = Scheduler()
    with (
        patch.object(lifecycle, "fetch_account_identity", identity),
        patch.object(lifecycle, "get_composio_service", AsyncMock),
        patch.object(lifecycle, "capture"),
        patch("app.services.integrations.integration_expiry.schedule_user_integrations_sync"),
    ):
        async with gated_postgres(scheduler) as db:
            await db.execute(
                "INSERT INTO users (id, email) VALUES ($1, $2)", user_id, "o@example.com"
            )
            await db.execute(
                "INSERT INTO integrations (integration_id, name, description, category, managed_by)"
                " VALUES ('gmail', 'Gmail', 'mail', 'communication', 'composio')"
            )
            await lifecycle.record_connected_account(user_id, integration, "ca_one")
            await scheduler.spawn(
                "expiry",
                expire_account(user_id, "gmail", "ca_one", trigger="webhook", reason="revoked"),
            )
            await scheduler.step("expiry", "pg.select user_integrations")
            await scheduler.step("expiry", "pg.commit")
            print("expiry has read the account list [ca_one] and is about to write it back")
            await scheduler.spawn(
                "connect", lifecycle.record_connected_account(user_id, integration, "ca_two")
            )
            await run_to_end(scheduler, "connect")
            print(f"connect finished: {scheduler.outcome('connect').outcome}")
            await run_to_end(scheduler, "expiry")
            rows = await db.fetch(
                "SELECT connected_account_id, expired_at IS NOT NULL AS dead FROM user_integration_accounts"
                " WHERE user_id = $1",
                user_id,
            )
    stored = {row["connected_account_id"]: row["dead"] for row in rows}
    print(f"accounts stored: {stored}")
    lost = "ca_two" not in stored
    print("REPRODUCED: the connected account ca_two is gone" if lost else "not reproduced")
    return 0 if lost else 1


sys.exit(asyncio.run(main()))
