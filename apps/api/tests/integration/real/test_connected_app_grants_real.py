"""What only real Postgres and Redis can prove about connected-app grants."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch
import uuid

from bson import ObjectId
from mcp.shared.auth import OAuthClientMetadata
from pydantic import AnyUrl
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
import app.db.postgresql as postgresql_module
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppClient,
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps import grants
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    generate_refresh_token,
    hash_refresh_token,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pg_engine", "real_redis")]

CLIENT = "claude-desktop"
APPS = (CLIENT, *(f"app-{n}" for n in range(8)))
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


@pytest.fixture(autouse=True)
async def registered_apps(pg_engine: AsyncEngine) -> None:
    """Register the apps a grant lists against; rows outlive the test, so the insert tolerates them."""
    now = datetime.now(UTC)
    async with get_db_session() as session:
        await session.execute(
            insert(ConnectedAppClient)
            .values(
                [
                    {
                        "client_id": client_id,
                        "client_metadata": OAuthClientMetadata(
                            redirect_uris=[AnyUrl("https://app.example/callback")]
                        ),
                        "client_id_issued_at": now,
                        "refreshed_at": now,
                    }
                    for client_id in APPS
                ]
            )
            .on_conflict_do_nothing(index_elements=[ConnectedAppClient.client_id])
        )
        await session.commit()


async def _listed(user_id: str) -> list[ConnectedAppGrant]:
    return [app.grant for app in await grants.list_connected_apps(user_id)]


@pytest.fixture
def user_id() -> str:
    return str(ObjectId())


async def _row(grant_id: str) -> ConnectedAppGrant:
    async with get_db_session() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


async def _insert_active(user_id: str, client_id: str) -> None:
    async with get_db_session() as session:
        session.add(
            ConnectedAppGrant(
                id=str(uuid.uuid4()),
                user_id=user_id,
                client_id=client_id,
                scopes=[READ],
                status=ConnectedAppGrantStatus.ACTIVE,
                refresh_token_hash=hash_refresh_token(generate_refresh_token()),
            )
        )
        await session.commit()


class TestSchema:
    async def test_the_scopes_are_stored_as_json_and_read_back_as_scopes(
        self, user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        async with get_db_session() as session:
            stored = (
                await session.execute(
                    text("SELECT scopes::text FROM connected_app_grants WHERE id = :id"),
                    {"id": issued.grant_id},
                )
            ).scalar_one()

        assert stored.replace(" ", "") == '["gaia:read","gaia:write"]'
        assert (await _row(issued.grant_id)).scopes == [READ, WRITE]


@pytest.fixture
async def one_pooled_connection(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncEngine]:
    """One pooled connection, so asyncpg reuses each statement past Postgres's five custom plans."""
    url, connect_args = postgresql_module._adapt_url_for_asyncpg(settings.POSTGRES_URL)
    engine = create_async_engine(url, pool_size=1, max_overflow=0, connect_args=connect_args)

    async def _get_engine() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", _get_engine)
    yield engine
    await engine.dispose()


class TestOneActiveGrantPerApp:
    async def test_the_database_refuses_a_second_active_grant_for_the_same_app(
        self, user_id: str
    ) -> None:
        await _insert_active(user_id, CLIENT)

        with pytest.raises(IntegrityError):
            await _insert_active(user_id, CLIENT)

    async def test_a_revoked_grant_does_not_block_a_new_active_one(self, user_id: str) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, first.grant_id)

        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert again.grant_id != first.grant_id
        assert (await _row(first.grant_id)).status == ConnectedAppGrantStatus.REVOKED

    async def test_another_user_may_hold_a_grant_to_the_same_app(self, user_id: str) -> None:
        await _insert_active(user_id, CLIENT)

        await _insert_active(str(ObjectId()), CLIENT)

    async def test_a_reconsent_on_an_idle_grant_expires_it_and_adds_a_fresh_one(
        self, user_id: str
    ) -> None:
        idle = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        async with get_db_session() as session:
            await session.execute(
                text(
                    "UPDATE connected_app_grants SET last_seen_at = now() - interval '91 days' "
                    "WHERE id = :id"
                ),
                {"id": idle.grant_id},
            )
            await session.commit()

        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert again.grant_id != idle.grant_id
        assert (await _row(idle.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE
        assert [grant.id for grant in await _listed(user_id)] == [again.grant_id]

    async def test_a_reconsent_updates_the_active_grant_instead_of_adding_a_second(
        self, user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        again = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        assert again.grant_id == first.grant_id
        assert (await _row(first.grant_id)).scopes == [READ, WRITE]
        assert len(await _listed(user_id)) == 1

    @pytest.mark.usefixtures("one_pooled_connection")
    async def test_consents_keep_working_once_postgres_caches_a_generic_plan(
        self, user_id: str
    ) -> None:
        clients = [f"app-{n}" for n in range(8)]

        for client_id in clients:
            await grants.authorize_grant(user_id, client_id, [READ], "dcr")
        again = await grants.authorize_grant(user_id, clients[0], [WRITE], "dcr")

        listed = await _listed(user_id)
        assert sorted(grant.client_id for grant in listed) == clients
        assert (await _row(again.grant_id)).scopes == [READ, WRITE]


class TestRotationInRealRedis:
    async def test_the_retry_record_lives_in_the_connected_app_namespace_and_serves_a_retry(
        self, user_id: str, real_redis: Redis
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        first = await grants.rotate(issued.refresh_token.get_secret_value())

        keys = await real_redis.keys(f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}*")

        assert keys == [
            f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}{hash_refresh_token(issued.refresh_token.get_secret_value())}"
        ]
        assert await grants.rotate(issued.refresh_token.get_secret_value()) == first

    async def test_two_concurrent_rotations_of_one_token_both_get_the_one_replacement(
        self, user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        captured.reset_mock()

        first, second = await asyncio.gather(
            grants.rotate(issued.refresh_token.get_secret_value()),
            grants.rotate(issued.refresh_token.get_secret_value()),
        )

        assert first == second
        assert (await grants.rotate(first.refresh_token)).credential_id == issued.grant_id
        assert (await _row(issued.grant_id)).status == ConnectedAppGrantStatus.ACTIVE
        captured.assert_not_called()

    async def test_a_replay_after_the_grace_revokes_the_grant(
        self, user_id: str, real_redis: Redis
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        rotated = await grants.rotate(issued.refresh_token.get_secret_value())
        await real_redis.flushdb()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token.get_secret_value())

        row = await _row(issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        with pytest.raises(CredentialRevoked):
            await grants.rotate(rotated.refresh_token)

    async def test_an_idle_grant_is_revoked_in_postgres(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        async with get_db_session() as session:
            await session.execute(
                text(
                    "UPDATE connected_app_grants SET last_seen_at = now() - interval '91 days' "
                    "WHERE id = :id"
                ),
                {"id": issued.grant_id},
            )
            await session.commit()

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())

        assert (await _row(issued.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE
