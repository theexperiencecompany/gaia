"""Reproduce the model's trace on the real function and a real Redis: a failed notify keeps the month's gate.

Run from the repo root with Redis at REDIS_URL:
  uv run --frozen --package gaia python verification/python-protocols/awaiting_founder/usage_heads_up_gate/repro.py
Real: notify_monthly_heads_up_once and its SET NX gate on a real Redis. Stubbed at seams: the
allowance window (needs the billing day from Postgres), and notification_service.notify, which
raises once (as a database blip would) and then records what it is asked to send.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.db.redis import redis_cache
from app.services import usage_heads_up


async def main() -> None:
    print(f"Redis: {os.environ['REDIS_URL']}")
    await redis_cache.client.ping()
    user = uuid.uuid4().hex[:24]
    window = f"repro-{uuid.uuid4().hex[:6]}"
    window_of = AsyncMock(return_value=(window, datetime.now(UTC) + timedelta(days=9)))
    notify = AsyncMock(side_effect=[ConnectionError("database blip"), None])
    with (
        patch.object(usage_heads_up, "monthly_allowance_window", window_of),
        patch.object(usage_heads_up.notification_service, "notify", notify),
    ):
        await usage_heads_up.notify_monthly_heads_up_once(user)
        print(
            f"call 1: notify attempted {notify.await_count} time(s), raised; swallowed by the function"
        )
        await usage_heads_up.notify_monthly_heads_up_once(user)
        print(
            f"call 2 (next LLM call, minutes later): notify attempted {notify.await_count} time(s) in total"
        )
    key = usage_heads_up.COST_BUDGET_NEAR_NOTIFIED_KEY.format(user_id=user, window=window)
    ttl = await redis_cache.client.ttl(key)
    print(f"gate key TTL left: {ttl}s ({ttl // 86400} days)")
    await redis_cache.client.delete(key)
    delivered = notify.await_count - 1
    if delivered == 0:
        print(
            "REPRODUCED: the user was never told, and the gate suppresses every later attempt this month"
        )
        sys.exit(1)
    print("not reproduced")


if __name__ == "__main__":
    asyncio.run(main())
