"""Two callbacks racing on one OAuth state token both get the state: the token is read, then deleted, in two commands.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/auth_oauth_state_consume/repro.py
Real: create_oauth_state, validate_and_consume_oauth_state and their Redis commands (fakeredis).
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import fakeredis
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.db.redis import redis_cache
from app.services.oauth.oauth_state_service import (
    create_oauth_state,
    validate_and_consume_oauth_state,
)

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


async def main() -> int:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", client):
        state = await create_oauth_state(USER_ID, "/integrations", "gmail")
        first, second = await asyncio.gather(
            validate_and_consume_oauth_state(state), validate_and_consume_oauth_state(state)
        )
        third = await validate_and_consume_oauth_state(state)
    print(f"callback A: {first}")
    print(f"callback B: {second}")
    print(f"callback C (after both): {third}")
    both = first is not None and second is not None
    print("REPRODUCED: one state token admitted two callbacks" if both else "not reproduced")
    return 0 if both else 1


sys.exit(asyncio.run(main()))
