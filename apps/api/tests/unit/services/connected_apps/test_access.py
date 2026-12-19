"""Opaque access tokens on fakeredis, resolved against grants on SQLite and a stubbed user read."""

import base64
from collections.abc import Iterator
import hashlib
from unittest.mock import AsyncMock, patch
import uuid

import fakeredis.aioredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.constants.connected_apps import (
    CONNECTED_APP_ACCESS_PREFIX,
    CONNECTED_APP_ACCESS_TOKEN_TTL,
    CONNECTED_APP_GRANT_IDLE_EXPIRY,
)
from app.db.redis import redis_cache
from app.db.repositories.users import user_repository
from app.models.connected_app import ConnectedAppAccess, ConnectedAppGrant, ConnectedAppScope
from app.services.connected_apps import access, grants
from app.services.connected_apps.access import AccessTokenRecord, ConnectedAppPrincipal
from app.services.connected_apps.grants import IssuedGrant
from tests.helpers import UNKNOWN_USER_ID, users_get
from tests.refresh_credential_fakes import NOON_UTC
from tests.unit.services.connected_apps.conftest import client_row

pytestmark = pytest.mark.unit

CLIENT = "7b4f2d3e-1a2b-4c5d-8e9f-0a1b2c3d4e5f"
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE
RW = ConnectedAppAccess.READ_WRITE


@pytest.fixture(autouse=True)
async def registered_app(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as session:
        session.add(client_row(CLIENT))
        await session.commit()


@pytest.fixture(autouse=True)
def users() -> Iterator[None]:
    with patch.object(user_repository, "get", AsyncMock(side_effect=users_get)):
        yield


async def _grant(user_id: str, *scopes: ConnectedAppScope) -> IssuedGrant:
    return await grants.authorize_grant(user_id, CLIENT, scopes, "dcr")


async def _mint(issued: IssuedGrant, ceiling: ConnectedAppAccess) -> str:
    minted = await access.mint_access_token(issued.grant_id, issued.credential_id, CLIENT, ceiling)
    return minted.token.get_secret_value()


@pytest.mark.usefixtures("fake_redis")
class TestTokens:
    async def test_a_minted_token_is_stored_under_its_digest_for_an_hour(
        self, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        minted = await access.mint_access_token("grant-1", "credential-1", CLIENT, RW)

        token = minted.token.get_secret_value()
        key = f"{CONNECTED_APP_ACCESS_PREFIX}{hashlib.sha256(token.encode()).hexdigest()}"
        assert len(token) >= 43
        assert minted.expires_in == int(CONNECTED_APP_ACCESS_TOKEN_TTL.total_seconds())
        assert await fake_redis.ttl(key) == pytest.approx(minted.expires_in, abs=1)
        assert token not in repr(minted)
        assert await access.load_access_token(token) == AccessTokenRecord(
            grant_id="grant-1",
            credential_id="credential-1",
            client_id=CLIENT,
            ceiling=RW,
            expires_at=int((NOON_UTC + CONNECTED_APP_ACCESS_TOKEN_TTL).timestamp()),
        )

    async def test_a_forgotten_or_unknown_token_loads_nothing(self) -> None:
        minted = await access.mint_access_token("grant-1", "credential-1", CLIENT, RW)

        await access.forget_access_token(minted.token.get_secret_value())

        assert await access.load_access_token(minted.token.get_secret_value()) is None
        assert await access.load_access_token("made-up") is None


@pytest.mark.usefixtures("fake_redis")
class TestResolveAccess:
    async def test_a_live_token_names_the_grant_the_user_and_the_effective_scopes(
        self, user_id: str
    ) -> None:
        issued = await _grant(user_id, WRITE)

        caller = await access.resolve_access(await _mint(issued, RW))

        assert caller is not None
        assert caller.principal == ConnectedAppPrincipal(
            grant_id=issued.grant_id,
            user_id=user_id,
            client_id=CLIENT,
            scopes=frozenset({READ, WRITE}),
        )
        assert caller.user.id == user_id

    async def test_the_tokens_ceiling_caps_a_wider_grant(self, user_id: str) -> None:
        issued = await _grant(user_id, WRITE)

        caller = await access.resolve_access(await _mint(issued, ConnectedAppAccess.READ))

        assert caller is not None and caller.principal.scopes == frozenset({READ})

    async def test_a_devices_read_ceiling_caps_a_grant_another_device_widened(
        self, user_id: str
    ) -> None:
        phone = await _grant(user_id, READ)
        await _grant(user_id, WRITE)

        caller = await access.resolve_access(await _mint(phone, RW))

        assert caller is not None and caller.principal.scopes == frozenset({READ})

    async def test_a_device_the_app_revoked_no_longer_answers_while_another_does(
        self, user_id: str
    ) -> None:
        phone = await _grant(user_id, READ)
        laptop = await _grant(user_id, WRITE)
        await grants.revoke_credential_by_app(phone.credential_id)

        assert await access.resolve_access(await _mint(phone, ConnectedAppAccess.READ)) is None
        assert await access.resolve_access(await _mint(laptop, RW)) is not None

    async def test_a_token_naming_another_grants_device_is_nobody(self, user_id: str) -> None:
        mine = await _grant(user_id, READ)
        minted = await access.mint_access_token(
            str(uuid.uuid4()), mine.credential_id, CLIENT, ConnectedAppAccess.READ
        )

        assert await access.resolve_access(minted.token.get_secret_value()) is None

    async def test_a_grant_narrowed_after_the_token_was_minted_lands_on_the_next_request(
        self, user_id: str
    ) -> None:
        issued = await _grant(user_id, WRITE)
        token = await _mint(issued, RW)
        await grants.narrow_to_read(user_id, issued.grant_id)

        caller = await access.resolve_access(token)

        assert caller is not None and caller.principal.scopes == frozenset({READ})

    async def test_a_revoked_grant_ends_its_tokens_at_once(self, user_id: str) -> None:
        issued = await _grant(user_id, READ)
        token = await _mint(issued, ConnectedAppAccess.READ)
        await grants.revoke_grant(user_id, issued.grant_id)

        assert await access.resolve_access(token) is None

    async def test_an_idle_grant_no_longer_answers(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await _grant(user_id, READ)
        token = await _mint(issued, ConnectedAppAccess.READ)
        async with sessions() as session:
            await session.execute(
                update(ConnectedAppGrant)
                .where(ConnectedAppGrant.id == issued.grant_id)
                .values(
                    last_seen_at=NOON_UTC.replace(tzinfo=None) - CONNECTED_APP_GRANT_IDLE_EXPIRY * 2
                )
            )
            await session.commit()

        assert await access.resolve_access(token) is None

    async def test_a_user_who_is_gone_is_nobody(self) -> None:
        issued = await _grant(UNKNOWN_USER_ID, READ)

        assert await access.resolve_access(await _mint(issued, ConnectedAppAccess.READ)) is None

    async def test_an_unknown_token_is_nobody(self) -> None:
        assert await access.resolve_access("made-up") is None

    async def test_a_redis_outage_raises_instead_of_answering_nobody(self) -> None:
        failing = AsyncMock()
        failing.get.side_effect = RedisConnectionError("redis is down")
        with (
            patch.object(redis_cache, "redis", failing),
            pytest.raises(RedisConnectionError),
        ):
            await access.resolve_access("any")


@pytest.mark.usefixtures("fake_redis")
class TestLiveAskGrant:
    async def test_a_live_write_grant_is_the_one_its_asks_run_under(self, user_id: str) -> None:
        grant_id = (await _grant(user_id, WRITE)).grant_id

        grant = await access.live_ask_grant(grant_id, user_id)

        assert grant is not None
        assert (grant.id, grant.user_id, grant.client_id) == (grant_id, user_id, CLIENT)

    async def test_a_revoked_grant_holds_no_ask(self, user_id: str) -> None:
        grant_id = (await _grant(user_id, WRITE)).grant_id
        await grants.revoke_grant(user_id, grant_id)

        assert await access.live_ask_grant(grant_id, user_id) is None

    async def test_another_users_grant_holds_no_ask(self, user_id: str) -> None:
        grant_id = (await _grant(user_id, WRITE)).grant_id

        assert await access.live_ask_grant(grant_id, UNKNOWN_USER_ID) is None

    async def test_a_grant_narrowed_to_read_holds_no_ask(self, user_id: str) -> None:
        grant_id = (await _grant(user_id, WRITE)).grant_id
        await grants.narrow_to_read(user_id, grant_id)

        assert await access.live_ask_grant(grant_id, user_id) is None


def test_every_credential_carries_the_configured_entropy() -> None:
    with patch.object(access, "CONNECTED_APP_SECRET_BYTES", 9):
        secret = access.new_secret()

    assert len(base64.urlsafe_b64decode(secret + "=" * (-len(secret) % 4))) == 9
