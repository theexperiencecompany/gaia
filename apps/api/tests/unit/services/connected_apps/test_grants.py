"""The connected-app grant lifecycle on a real SQLite session; only PostHog capture and the retry cache are doubles."""

from collections.abc import AsyncIterator, Iterator
import contextlib
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.sql_base import Base
from app.models.connected_app import (
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services import refresh_credential
from app.services.connected_apps import grants
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    RetryRecordNotStored,
    generate_refresh_token,
    hash_refresh_token,
)
from shared.py.analytics.catalog.connected_apps import ConnectedAppRevoked
from tests.connected_app_factories import SeededGrant, seed_grant
from tests.helpers import captured_wide_event
from tests.refresh_credential_fakes import NOON_UTC, ClockAtUtcPlusThree, RotationRetryCache

pytestmark = pytest.mark.unit

CLIENT = "claude-desktop"
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[ConnectedAppGrant.__table__])
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with (
        patch.object(grants, "get_db_session", _session),
        patch.object(refresh_credential, "get_db_session", _session),
    ):
        yield maker
    await engine.dispose()


@pytest.fixture
def cache() -> Iterator[RotationRetryCache]:
    fake = RotationRetryCache()
    with patch.object(refresh_credential, "redis_cache", fake):
        yield fake


@pytest.fixture(autouse=True)
def stores(sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache) -> Iterator[None]:
    with (
        patch.object(grants, "datetime", ClockAtUtcPlusThree),
        patch.object(refresh_credential, "datetime", ClockAtUtcPlusThree),
    ):
        yield


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


@pytest.fixture
def user_id() -> str:
    return str(ObjectId())


NOON = NOON_UTC.replace(tzinfo=None)  # SQLite stores instants without their zone
_JUST_PAST_THE_IDLE_LIMIT = NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY - timedelta(seconds=1)


def _events(captured: MagicMock) -> list[object]:
    return [call.args[1] for call in captured.call_args_list]


async def _row(sessions: async_sessionmaker[AsyncSession], grant_id: str) -> ConnectedAppGrant:
    async with sessions() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


async def _set(
    sessions: async_sessionmaker[AsyncSession],
    grant_id: str,
    **values: datetime | ConnectedAppGrantStatus | ConnectedAppRevokeReason,
) -> None:
    async with sessions() as session:
        await session.execute(
            update(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id).values(**values)
        )
        await session.commit()


async def _consented(
    sessions: async_sessionmaker[AsyncSession],
    user_id: str,
    client_id: str = CLIENT,
    scopes: tuple[ConnectedAppScope, ...] = (READ,),
) -> SeededGrant:
    async with sessions() as session:
        return await seed_grant(session, user_id, client_id, last_seen_at=NOON, scopes=scopes)


class TestStoredShape:
    async def test_enums_are_stored_as_their_plain_values(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        await _consented(sessions, user_id, scopes=(READ, WRITE))
        await grants.revoke_all_for_removed_member(user_id)

        async with sessions() as session:
            stored = (
                await session.execute(
                    text("SELECT status, revoke_reason, scopes FROM connected_app_grants")
                )
            ).one()

        assert tuple(stored) == ("revoked", "member_removed", '["gaia:read", "gaia:write"]')


class TestRefreshReuse:
    async def test_a_replayed_token_revokes_the_grant_and_the_newest_token_dies_with_it(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
        cache: RotationRetryCache,
    ) -> None:
        issued = await _consented(sessions, user_id)
        rotated = await grants.rotate(issued.refresh_token)
        cache.store.clear()
        captured.reset_mock()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token)

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        with pytest.raises(CredentialRevoked):
            await grants.rotate(rotated.refresh_token)
        assert _events(captured) == [ConnectedAppRevoked(reason="refresh_reuse")]

    async def test_an_unknown_token_revokes_nothing(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await _consented(sessions, user_id)

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(generate_refresh_token())

        assert (await _row(sessions, issued.grant_id)).status == ConnectedAppGrantStatus.ACTIVE

    async def test_a_replay_revokes_only_the_grant_that_was_replayed(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        cache: RotationRetryCache,
    ) -> None:
        replayed = await _consented(sessions, user_id, "app-one")
        bystander = await _consented(sessions, user_id, "app-two")
        await grants.rotate(replayed.refresh_token)
        await grants.rotate(bystander.refresh_token)
        cache.store.clear()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(replayed.refresh_token)

        assert (await _row(sessions, replayed.grant_id)).status == ConnectedAppGrantStatus.REVOKED
        assert (await _row(sessions, bystander.grant_id)).status == ConnectedAppGrantStatus.ACTIVE


class TestRetryGrace:
    async def test_a_retry_of_a_lost_response_gets_the_same_replacement(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
    ) -> None:
        issued = await _consented(sessions, user_id)
        first = await grants.rotate(issued.refresh_token)
        captured.reset_mock()

        retried = await grants.rotate(issued.refresh_token)

        assert retried == first
        assert (await _row(sessions, issued.grant_id)).refresh_token_hash == hash_refresh_token(
            first.refresh_token
        )
        captured.assert_not_called()

    async def test_the_retry_record_lives_in_the_connected_app_namespace(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        cache: RotationRetryCache,
    ) -> None:
        issued = await _consented(sessions, user_id)
        await grants.rotate(issued.refresh_token)

        assert list(cache.store) == [
            f"connectedapp:refreshretry:{hash_refresh_token(issued.refresh_token)}"
        ]

    async def test_a_rotation_whose_retry_record_was_not_stored_keeps_the_grant_and_its_token(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        cache: RotationRetryCache,
        captured: MagicMock,
    ) -> None:
        issued = await _consented(sessions, user_id)
        token = issued.refresh_token
        captured.reset_mock()

        with (
            patch.object(cache, "set", AsyncMock(return_value=False)),
            pytest.raises(RetryRecordNotStored),
        ):
            await grants.rotate(token)

        row = await _row(sessions, issued.grant_id)
        assert (row.status, row.revoke_reason) == (ConnectedAppGrantStatus.ACTIVE, None)
        assert row.refresh_token_hash == hash_refresh_token(token)
        captured.assert_not_called()
        assert (await grants.rotate(token)).credential_id == issued.grant_id

    async def test_a_retry_after_a_revoke_is_refused(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await _consented(sessions, user_id)
        await grants.rotate(issued.refresh_token)
        await grants.revoke_all_for_removed_member(user_id)

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token)


class TestIdleExpiry:
    async def test_a_grant_idle_past_the_limit_refuses_rotation_and_is_revoked_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await _consented(sessions, user_id)
        await _set(
            sessions,
            issued.grant_id,
            last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY - timedelta(seconds=1),
        )
        captured.reset_mock()

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token)

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.IDLE
        assert row.revoked_at == NOON
        assert _events(captured) == [ConnectedAppRevoked(reason="idle")]

    async def test_a_grant_idle_for_exactly_the_limit_still_rotates_and_is_marked_seen(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await _consented(sessions, user_id)
        await _set(sessions, issued.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY)

        await grants.rotate(issued.refresh_token)

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.ACTIVE
        assert row.last_seen_at == NOON

    async def test_only_the_idle_grant_of_a_user_expires(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        stale = await _consented(sessions, user_id, "stale-app")
        fresh = await _consented(sessions, user_id, "fresh-app")
        await _set(
            sessions, stale.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY * 2
        )

        with pytest.raises(CredentialRevoked):
            await grants.rotate(stale.refresh_token)

        assert (await _row(sessions, fresh.grant_id)).status == ConnectedAppGrantStatus.ACTIVE

    async def test_rotating_a_fresh_grant_does_not_expire_a_stale_one(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        stale = await _consented(sessions, user_id, "stale-app")
        fresh = await _consented(sessions, user_id, "fresh-app")
        await _set(
            sessions, stale.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY * 2
        )

        await grants.rotate(fresh.refresh_token)

        assert (await _row(sessions, stale.grant_id)).status == ConnectedAppGrantStatus.ACTIVE

    async def test_an_unknown_token_is_not_taken_for_an_idle_grant(self, user_id: str) -> None:
        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(generate_refresh_token())

    async def test_a_replay_on_an_idle_grant_revokes_it_as_idle_not_as_refresh_reuse(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
        cache: RotationRetryCache,
    ) -> None:
        idle = await _consented(sessions, user_id)
        await grants.rotate(idle.refresh_token)
        cache.store.clear()
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)
        captured.reset_mock()

        with pytest.raises(CredentialRevoked):
            await grants.rotate(idle.refresh_token)

        assert (await _row(sessions, idle.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE
        assert _events(captured) == [ConnectedAppRevoked(reason="idle")]

    async def test_removing_a_member_leaves_their_idle_grant_to_expire_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        idle = await _consented(sessions, user_id, "idle-app")
        await _consented(sessions, user_id, "live-app")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)

        assert await grants.revoke_all_for_removed_member(user_id) == 1

        assert (await _row(sessions, idle.grant_id)).revoke_reason is None


class TestMemberRemoval:
    async def test_every_active_grant_of_the_member_is_revoked_and_no_one_elses(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        mine = [
            await _consented(sessions, user_id, "app-one"),
            await _consented(sessions, user_id, "app-two", scopes=(READ, WRITE)),
        ]
        already_gone = await _consented(sessions, user_id, "app-three")
        await _set(
            sessions,
            already_gone.grant_id,
            status=ConnectedAppGrantStatus.REVOKED,
            revoke_reason=ConnectedAppRevokeReason.REFRESH_REUSE,
        )
        bystander = await _consented(sessions, str(ObjectId()), "app-one")
        captured.reset_mock()

        assert await grants.revoke_all_for_removed_member(user_id) == 2

        for issued in mine:
            row = await _row(sessions, issued.grant_id)
            assert row.status == ConnectedAppGrantStatus.REVOKED
            assert row.revoke_reason == ConnectedAppRevokeReason.MEMBER_REMOVED
        gone = await _row(sessions, already_gone.grant_id)
        assert gone.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        assert (await _row(sessions, bystander.grant_id)).status == ConnectedAppGrantStatus.ACTIVE
        assert _events(captured) == [ConnectedAppRevoked(reason="member_removed")] * 2

    async def test_each_revoked_grant_is_audited_under_the_member(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await _consented(sessions, user_id)

        async with captured_wide_event() as event:
            await grants.revoke_all_for_removed_member(user_id)

        assert event["audit"] == [
            {
                "msg": "connected app grant revoked",
                "actor": user_id,
                "resource": issued.grant_id,
                "reason": "member_removed",
            }
        ]

    async def test_a_member_with_no_grants_costs_nothing(
        self, user_id: str, captured: MagicMock
    ) -> None:
        assert await grants.revoke_all_for_removed_member(user_id) == 0

        captured.assert_not_called()
