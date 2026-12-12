"""What only real Postgres and Redis can prove about connected-app grants."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from bson import ObjectId
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.db.postgresql import get_db_session
from app.models.connected_app import (
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps import grants
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    hash_refresh_token,
)
from tests.connected_app_factories import SeededGrant, seed_grant

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pg_engine", "real_redis")]

CLIENT = "claude-desktop"
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


@pytest.fixture
def user_id() -> str:
    return str(ObjectId())


async def _row(grant_id: str) -> ConnectedAppGrant:
    async with get_db_session() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


async def _consented(
    user_id: str, client_id: str = CLIENT, scopes: tuple[ConnectedAppScope, ...] = (READ,)
) -> SeededGrant:
    async with get_db_session() as session:
        return await seed_grant(
            session, user_id, client_id, last_seen_at=datetime.now(UTC), scopes=scopes
        )


class TestSchema:
    async def test_the_scopes_are_stored_as_json_and_read_back_as_scopes(
        self, user_id: str
    ) -> None:
        issued = await _consented(user_id, scopes=(READ, WRITE))

        async with get_db_session() as session:
            stored = (
                await session.execute(
                    text("SELECT scopes::text FROM connected_app_grants WHERE id = :id"),
                    {"id": issued.grant_id},
                )
            ).scalar_one()

        assert stored.replace(" ", "") == '["gaia:read","gaia:write"]'
        assert (await _row(issued.grant_id)).scopes == [READ, WRITE]


class TestOneActiveGrantPerApp:
    async def test_the_database_refuses_a_second_active_grant_for_the_same_app(
        self, user_id: str
    ) -> None:
        await _consented(user_id, CLIENT)

        with pytest.raises(IntegrityError):
            await _consented(user_id, CLIENT)

    async def test_a_revoked_grant_does_not_block_a_new_active_one(self, user_id: str) -> None:
        first = await _consented(user_id)
        await grants.revoke_all_for_removed_member(user_id)

        again = await _consented(user_id)

        assert again.grant_id != first.grant_id
        assert (await _row(first.grant_id)).status == ConnectedAppGrantStatus.REVOKED

    async def test_another_user_may_hold_a_grant_to_the_same_app(self, user_id: str) -> None:
        await _consented(user_id, CLIENT)

        await _consented(str(ObjectId()), CLIENT)


class TestRotationInRealRedis:
    async def test_the_retry_record_lives_in_the_connected_app_namespace_and_serves_a_retry(
        self, user_id: str, real_redis: Redis
    ) -> None:
        issued = await _consented(user_id)
        first = await grants.rotate(issued.refresh_token)

        keys = await real_redis.keys(f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}*")

        assert keys == [
            f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}{hash_refresh_token(issued.refresh_token)}"
        ]
        assert await grants.rotate(issued.refresh_token) == first

    async def test_two_concurrent_rotations_of_one_token_both_get_the_one_replacement(
        self, user_id: str, captured: MagicMock
    ) -> None:
        issued = await _consented(user_id)
        captured.reset_mock()

        first, second = await asyncio.gather(
            grants.rotate(issued.refresh_token),
            grants.rotate(issued.refresh_token),
        )

        assert first == second
        assert (await grants.rotate(first.refresh_token)).credential_id == issued.grant_id
        assert (await _row(issued.grant_id)).status == ConnectedAppGrantStatus.ACTIVE
        captured.assert_not_called()

    async def test_a_replay_after_the_grace_revokes_the_grant(
        self, user_id: str, real_redis: Redis
    ) -> None:
        issued = await _consented(user_id)
        rotated = await grants.rotate(issued.refresh_token)
        await real_redis.flushdb()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token)

        row = await _row(issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        with pytest.raises(CredentialRevoked):
            await grants.rotate(rotated.refresh_token)

    async def test_an_idle_grant_is_revoked_in_postgres(self, user_id: str) -> None:
        issued = await _consented(user_id)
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
            await grants.rotate(issued.refresh_token)

        assert (await _row(issued.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE
