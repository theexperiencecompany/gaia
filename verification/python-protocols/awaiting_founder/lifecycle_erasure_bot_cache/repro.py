"""Erasing an account leaves its bot-auth cache entry (name, email, user id) in Redis for ten minutes.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/lifecycle_erasure_bot_cache/repro.py
Real: BotAuthMiddleware._authenticate_platform and its get_cache/set_cache (fakeredis), and the
erasure script's _redis_user_keys sweep. Stubbed: resolve_bot_user (answers the linked user, then
nothing once the user is erased, as get_by_platform_id does after the cascade).
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import fakeredis
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.core import bot_auth_middleware as mw
from app.db.redis import redis_cache
from app.models.user_models import UserDocument
from app.scripts.delete_user_account import _redis_user_keys
from app.utils.auth_utils import bot_user_cache_key, build_user_context

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PLATFORM, PLATFORM_USER = "telegram", "5550001"


async def main() -> int:
    server = fakeredis.FakeServer()
    aclient = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    sync_client = fakeredis.FakeRedis(server=server)
    user = build_user_context(
        UserDocument(id=USER_ID, email="erased@example.com", name="Erased Person"),
        auth_provider="bot:telegram",
        bot_authenticated=True,
    )
    resolve = AsyncMock(return_value=user)
    with (
        patch.object(redis_cache, "redis", aclient),
        patch.object(mw, "resolve_bot_user", resolve),
    ):
        middleware = mw.BotAuthMiddleware(MagicMock())
        before = await middleware._authenticate_platform(PLATFORM, PLATFORM_USER)
        print(f"before erasure: authenticated as {before.user_id if before else None}")

        swept = _redis_user_keys(sync_client, USER_ID)
        await aclient.unlink(*swept) if swept else None
        resolve.return_value = None  # the users row and its bot link are gone
        remaining = sorted(await aclient.keys("*"))
        after = await middleware._authenticate_platform(PLATFORM, PLATFORM_USER)
        ttl = await aclient.ttl(bot_user_cache_key(PLATFORM, PLATFORM_USER))

    print(f"erasure's Redis sweep (*uid*) removed: {swept}")
    print(f"keys left in Redis: {remaining} (ttl {ttl}s)")
    print(
        f"after erasure: authenticated as {after.user_id if after else None}, email {after.email if after else None}"
    )
    reproduced = after is not None
    print(
        "REPRODUCED: the erased user still authenticates, and its email sits in Redis"
        if reproduced
        else "not reproduced"
    )
    return 0 if reproduced else 1


sys.exit(asyncio.run(main()))
