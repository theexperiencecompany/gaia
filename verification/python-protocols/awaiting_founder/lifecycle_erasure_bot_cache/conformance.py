"""Replay the erasure model on the real bot-auth lookup and the erasure script's real Redis sweep.

Real: BotAuthMiddleware._authenticate_platform with get_cache/set_cache, _redis_user_keys (fakeredis).
Stubbed: resolve_bot_user answers the user while the model's users row exists.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
from harness.interleave import ConformanceError, follow
from harness.traces import Behaviour, Step

from app.core import bot_auth_middleware as mw
from app.db.redis import redis_cache
from app.models.user_models import UserDocument
from app.scripts.delete_user_account import _redis_user_keys
from app.utils.auth_utils import bot_user_cache_key, build_user_context

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
PLATFORM, PLATFORM_USER = "telegram", "5550001"


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    server = fakeredis.FakeServer()
    client = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    sync_client = fakeredis.FakeRedis(server=server)
    user = build_user_context(
        UserDocument(id=USER_ID, email="a@example.com", name="A"),
        auth_provider="bot:telegram",
        bot_authenticated=True,
    )
    row = {"exists": True}

    async def resolve(*_: object) -> object:
        return user if row["exists"] else None

    middleware = mw.BotAuthMiddleware(MagicMock())
    served_after_erase = {"seen": False}

    async def take(step: Step) -> None:
        if step.action == "bot_request":
            answer = await middleware._authenticate_platform(PLATFORM, PLATFORM_USER)
            if answer is not None and not row["exists"]:
                served_after_erase["seen"] = True
        else:
            row["exists"] = False
            swept = _redis_user_keys(sync_client, USER_ID)
            if swept:
                await client.unlink(*swept)

    async def check(model: dict[str, object]) -> None:
        _expect(
            "cache",
            model["cache"],
            bool(await client.exists(bot_user_cache_key(PLATFORM, PLATFORM_USER))),
        )
        _expect(
            "authenticated_after_erase",
            model["authenticated_after_erase"],
            served_after_erase["seen"],
        )

    with (
        patch.object(redis_cache, "redis", client),
        patch.object(mw, "resolve_bot_user", AsyncMock(side_effect=resolve)),
    ):
        await follow(behaviour, take, check)
    await client.aclose()


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
