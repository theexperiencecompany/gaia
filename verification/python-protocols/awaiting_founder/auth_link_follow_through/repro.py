"""Two redemptions of one platform link by one user both run the link's follow-through.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/auth_link_follow_through/repro.py
Real: complete_platform_link, PlatformLinkService.link_account, the users repository and a migrated
Postgres. The two calls are paused at their Postgres statements by the verification harness so that both
read "no link yet" before either writes: the order a double-clicked or retried link request gives.
Stubbed (outputs, not state): the greeting, the account sync, onboarding, analytics and the day-zero job.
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

from app.services import (
    platform_link_completion as completion,
    platform_link_service as link_service,
)
from shared.py.ids import new_object_id

WRITE = "pg.insert user_platform_links"


async def advance_to(scheduler: Scheduler, actor: str, gate: str) -> None:
    while scheduler.at(actor) != gate:
        await scheduler.step(actor, scheduler.at(actor))


async def run_to_end(scheduler: Scheduler, actor: str) -> None:
    while (at := scheduler.at(actor)) != "finished":
        await scheduler.step(actor, at)


async def main() -> int:
    user_id = new_object_id()
    scheduler = Scheduler()
    greeting, analytics, day_zero = AsyncMock(), AsyncMock(), AsyncMock()
    with (
        patch.object(completion, "notify_account_linked", greeting),
        patch.object(completion, "schedule_account_sync"),
        patch.object(completion, "complete_onboarding_on_platform_link", AsyncMock()),
        patch.object(completion, "capture", analytics),
        patch.object(link_service, "_enqueue_day_zero_hello", day_zero),
    ):
        async with gated_postgres(scheduler) as db:
            await db.execute(
                "INSERT INTO users (id, email) VALUES ($1, $2)", user_id, "o@example.com"
            )
            for actor in ("first", "second"):
                await scheduler.spawn(
                    actor, completion.complete_platform_link(user_id, "telegram", "tg-1")
                )
                await advance_to(scheduler, actor, WRITE)
            for actor in ("first", "second"):
                await run_to_end(scheduler, actor)
            links = await db.fetch(
                "SELECT platform_user_id FROM user_platform_links WHERE user_id = $1", user_id
            )
    print(f"links stored: {len(links)}")
    print(f"'you're connected' greetings sent: {greeting.await_count}")
    print(f"day-zero hello jobs queued: {day_zero.await_count}")
    print(f"IntegrationConnected analytics captured: {analytics.call_count}")
    twice = greeting.await_count == 2
    print("REPRODUCED: one link, two follow-throughs" if twice else "not reproduced")
    return 0 if twice else 1


sys.exit(asyncio.run(main()))
