"""A rotation while Redis is down must never cost a connected app its grant or its device credential."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock, patch

from bson import ObjectId
import pytest
from redis.asyncio import Redis
from sqlalchemy import select

from app.db.postgresql import get_db_session
from app.db.redis import redis_cache
from app.models.connected_app import (
    ConnectedAppCredential,
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppScope,
)
from app.services.connected_apps import grants
from app.services.refresh_credential import RetryRecordNotStored, hash_refresh_token

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pg_engine")]

UNREACHABLE_REDIS_URL = "redis://127.0.0.1:1"


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


@pytest.fixture
async def redis_down(real_redis: Redis, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """Point the app's real RedisCache at a port nothing listens on."""
    dead = Redis.from_url(UNREACHABLE_REDIS_URL, decode_responses=True)
    monkeypatch.setattr(redis_cache, "redis", dead)
    yield
    await dead.aclose()


async def _grant(grant_id: str) -> ConnectedAppGrant:
    async with get_db_session() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


@pytest.mark.usefixtures("redis_down")
async def test_concurrent_rotations_while_redis_is_down_fail_retryably_and_leave_the_grant_active(
    real_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    issued = await grants.authorize_grant(
        str(ObjectId()), "claude-desktop", [ConnectedAppScope.READ], "dcr"
    )
    token = issued.refresh_token.get_secret_value()

    outcomes = await asyncio.gather(
        grants.rotate(token), grants.rotate(token), return_exceptions=True
    )

    assert [type(outcome) for outcome in outcomes] == [RetryRecordNotStored] * 2
    grant = await _grant(issued.grant_id)
    assert (grant.status, grant.revoke_reason) == (ConnectedAppGrantStatus.ACTIVE, None)
    async with get_db_session() as session:
        device = await session.get(ConnectedAppCredential, issued.credential_id)
    assert device is not None and device.refresh_token_hash == hash_refresh_token(token)
    monkeypatch.setattr(redis_cache, "redis", real_redis)
    assert (await grants.rotate(token)).credential_id == issued.credential_id
