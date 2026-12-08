"""The connected-app grant lifecycle on a real SQLite session; only PostHog capture and the retry cache are doubles."""

from collections.abc import Iterator
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from bson import ObjectId
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.models.connected_app import (
    ConnectedAppAccess,
    ConnectedAppCredential,
    ConnectedAppGrant,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps import grants
from app.services.refresh_credential import (
    CredentialRevoked,
    InvalidRefreshToken,
    RetryRecordNotStored,
    generate_refresh_token,
    hash_refresh_token,
)
from shared.py.analytics.catalog.connected_apps import (
    ConnectedAppAccessNarrowed,
    ConnectedAppAuthorized,
    ConnectedAppRevoked,
)
from tests.helpers import captured_wide_event
from tests.refresh_credential_fakes import NOON_UTC, RotationRetryCache
from tests.unit.services.connected_apps.conftest import client_row

pytestmark = pytest.mark.unit

CLIENT = "claude-desktop"
CIMD_CLIENT = "https://claude.ai/.well-known/oauth-client"
# Every app the tests consent to; a grant lists only once its client row exists.
APPS = (
    CLIENT,
    CIMD_CLIENT,
    "app-one",
    "app-two",
    "app-three",
    "a-older",
    "z-newer",
    "revoked",
    "theirs",
    "stale-app",
    "fresh-app",
    "idle-app",
    "edge-app",
    "live-app",
)
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE


@pytest.fixture(autouse=True)
async def registered_apps(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as session:
        session.add_all(client_row(client_id, client_name=client_id) for client_id in APPS)
        await session.commit()


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch.object(grants, "capture") as capture:
        yield capture


NOON = NOON_UTC.replace(tzinfo=None)  # SQLite stores instants without their zone
_JUST_PAST_THE_IDLE_LIMIT = NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY - timedelta(seconds=1)


async def _listed(user_id: str) -> list[str]:
    return [app.grant.id for app in await grants.list_connected_apps(user_id)]


def _events(captured: MagicMock) -> list[object]:
    return [call.args[1] for call in captured.call_args_list]


async def _row(sessions: async_sessionmaker[AsyncSession], grant_id: str) -> ConnectedAppGrant:
    async with sessions() as session:
        return (
            await session.execute(select(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id))
        ).scalar_one()


async def _credential(
    sessions: async_sessionmaker[AsyncSession], credential_id: str
) -> ConnectedAppCredential:
    async with sessions() as session:
        found = await session.get(ConnectedAppCredential, credential_id)
    assert found is not None
    return found


async def _is_live(sessions: async_sessionmaker[AsyncSession], grant_id: str) -> bool:
    row = await _row(sessions, grant_id)
    last_seen = row.last_seen_at
    return (
        row.status == ConnectedAppGrantStatus.ACTIVE
        and last_seen is not None
        and last_seen >= NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY
    )


async def _set(
    sessions: async_sessionmaker[AsyncSession], grant_id: str, **values: datetime
) -> None:
    async with sessions() as session:
        await session.execute(
            update(ConnectedAppGrant).where(ConnectedAppGrant.id == grant_id).values(**values)
        )
        await session.commit()


class TestConsent:
    async def test_a_read_consent_creates_an_active_read_only_grant_and_one_device_credential(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        row = await _row(sessions, issued.grant_id)
        assert (row.user_id, row.client_id) == (user_id, CLIENT)
        assert row.scopes == [READ]
        assert row.status == ConnectedAppGrantStatus.ACTIVE
        assert row.last_seen_at == NOON
        assert row.revoked_at is None
        assert row.revoke_reason is None
        device = await _credential(sessions, issued.credential_id)
        assert (device.grant_id, device.user_id) == (issued.grant_id, user_id)
        assert device.scopes == [READ]
        assert device.status == ConnectedAppGrantStatus.ACTIVE
        assert device.refresh_token_hash == hash_refresh_token(
            issued.refresh_token.get_secret_value()
        )
        assert device.previous_refresh_token_hash is None
        assert device.last_seen_at == NOON
        assert _events(captured) == [
            ConnectedAppAuthorized(registration="dcr", access="read", reauthorized=False)
        ]

    async def test_the_issued_refresh_token_stays_out_of_its_repr(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert issued.refresh_token.get_secret_value() not in repr(issued)

    async def test_a_write_consent_holds_read_too(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "cimd")

        assert (await _row(sessions, issued.grant_id)).scopes == [READ, WRITE]
        assert _events(captured) == [
            ConnectedAppAuthorized(registration="cimd", access="read_write", reauthorized=False)
        ]

    async def test_the_refresh_token_it_hands_out_rotates(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        rotated = await grants.rotate(issued.refresh_token.get_secret_value())

        assert (rotated.credential_id, rotated.user_id) == (issued.credential_id, user_id)

    async def test_two_apps_of_one_user_hold_separate_grants(self, user_id: str) -> None:
        first = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        second = await grants.authorize_grant(user_id, "app-two", [WRITE], "dcr")

        assert first.grant_id != second.grant_id
        assert set(await _listed(user_id)) == {first.grant_id, second.grant_id}

    async def test_two_users_may_each_grant_the_same_app(self, user_id: str) -> None:
        mine = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        theirs = await grants.authorize_grant(str(ObjectId()), CLIENT, [READ], "dcr")

        assert mine.grant_id != theirs.grant_id


class TestConsentAudit:
    async def test_each_consent_is_audited_with_the_access_and_whether_it_reauthorized(
        self, user_id: str
    ) -> None:
        async with captured_wide_event() as first:
            issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        async with captured_wide_event() as second:
            await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        record = {
            "msg": "connected app authorized",
            "actor": user_id,
            "resource": issued.grant_id,
            "client_id": CLIENT,
        }
        assert first["audit"] == [{**record, "access": "read", "reauthorized": False}]
        assert second["audit"] == [{**record, "access": "read_write", "reauthorized": True}]


class TestStoredShape:
    async def test_enums_are_stored_as_their_plain_values(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)

        async with sessions() as session:
            stored = (
                await session.execute(
                    text("SELECT status, revoke_reason, scopes FROM connected_app_grants")
                )
            ).one()

        assert tuple(stored) == ("revoked", "user", '["gaia:read", "gaia:write"]')


class TestReconsent:
    async def test_it_widens_the_grant_in_place_and_gives_the_new_device_its_own_credential(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        captured.reset_mock()

        again = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        assert again.grant_id == first.grant_id
        assert again.credential_id != first.credential_id
        assert again.refresh_token.get_secret_value() != first.refresh_token.get_secret_value()
        assert (await _row(sessions, first.grant_id)).scopes == [READ, WRITE]
        assert (await _credential(sessions, first.credential_id)).scopes == [READ]
        assert (await _credential(sessions, again.credential_id)).scopes == [READ, WRITE]
        assert await _listed(user_id) == [first.grant_id]
        assert _events(captured) == [
            ConnectedAppAuthorized(registration="dcr", access="read_write", reauthorized=True)
        ]

    async def test_on_an_idle_grant_it_expires_the_old_one_and_authorizes_afresh(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        long_ago = NOON - timedelta(days=400)
        await _set(
            sessions, first.grant_id, created_at=long_ago, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT
        )
        captured.reset_mock()

        again = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        assert again.grant_id != first.grant_id
        expired = await _row(sessions, first.grant_id)
        assert (expired.status, expired.revoke_reason) == (
            ConnectedAppGrantStatus.REVOKED,
            ConnectedAppRevokeReason.IDLE,
        )
        fresh = await _row(sessions, again.grant_id)
        assert fresh.created_at > long_ago
        assert await _listed(user_id) == [again.grant_id]
        assert _events(captured) == [
            ConnectedAppRevoked(reason="idle"),
            ConnectedAppAuthorized(registration="dcr", access="read_write", reauthorized=False),
        ]
        with pytest.raises(CredentialRevoked):
            await grants.rotate(first.refresh_token.get_secret_value())

    async def test_consent_expires_only_the_idle_grant_of_that_user_and_app(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        other_app = await grants.authorize_grant(user_id, "other-app", [READ], "dcr")
        other_user = await grants.authorize_grant(str(ObjectId()), CLIENT, [READ], "dcr")
        for bystander in (other_app, other_user):
            await _set(sessions, bystander.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)

        await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        for bystander in (other_app, other_user):
            assert (await _row(sessions, bystander.grant_id)).revoke_reason is None

    async def test_a_read_consent_on_another_device_leaves_the_grant_and_the_first_device_writing(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert (await _row(sessions, first.grant_id)).scopes == [READ, WRITE]
        assert (await _credential(sessions, first.credential_id)).scopes == [READ, WRITE]
        assert (await _credential(sessions, again.credential_id)).scopes == [READ]

    async def test_it_renews_the_idle_clock_and_leaves_the_first_devices_rotation_alone(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        rotated = await grants.rotate(first.refresh_token.get_secret_value())
        await _set(sessions, first.grant_id, last_seen_at=NOON - timedelta(days=60))

        await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert (await _row(sessions, first.grant_id)).last_seen_at == NOON
        device = await _credential(sessions, first.credential_id)
        assert device.refresh_token_hash == hash_refresh_token(rotated.refresh_token)
        assert device.previous_refresh_token_hash == hash_refresh_token(
            first.refresh_token.get_secret_value()
        )

    async def test_the_first_devices_token_keeps_working_beside_the_new_ones(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert (
            await grants.rotate(first.refresh_token.get_secret_value())
        ).credential_id == first.credential_id
        assert (
            await grants.rotate(again.refresh_token.get_secret_value())
        ).credential_id == again.credential_id
        assert await _is_live(sessions, first.grant_id)

    async def test_after_a_revoke_the_same_app_gets_a_new_grant(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, first.grant_id)

        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert again.grant_id != first.grant_id
        assert (await _row(sessions, first.grant_id)).status == ConnectedAppGrantStatus.REVOKED
        assert (await _row(sessions, first.grant_id)).revoke_reason == ConnectedAppRevokeReason.USER
        assert (await _row(sessions, again.grant_id)).status == ConnectedAppGrantStatus.ACTIVE

    async def test_a_revoked_grants_write_is_not_carried_into_the_new_one(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        await grants.revoke_grant(user_id, first.grant_id)

        again = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert (await _row(sessions, again.grant_id)).scopes == [READ]

    async def test_another_users_write_to_the_same_app_is_not_carried_into_this_grant(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        await grants.authorize_grant(str(ObjectId()), CLIENT, [WRITE], "dcr")

        mine = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert (await _row(sessions, mine.grant_id)).scopes == [READ]


class TestRevoke:
    async def test_the_owner_revokes_the_grant_and_its_access_stops(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        captured.reset_mock()

        async with captured_wide_event() as event:
            assert await grants.revoke_grant(user_id, issued.grant_id) is True

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.USER
        assert row.revoked_at == NOON
        assert event["audit"] == [
            {
                "msg": "connected app grant revoked",
                "actor": user_id,
                "resource": issued.grant_id,
                "reason": "user",
            }
        ]
        assert not await _is_live(sessions, issued.grant_id)
        assert await _listed(user_id) == []
        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())
        assert _events(captured) == [ConnectedAppRevoked(reason="user")]

    async def test_a_second_revoke_does_nothing_and_emits_nothing(
        self, user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)
        captured.reset_mock()

        assert await grants.revoke_grant(user_id, issued.grant_id) is False

        captured.assert_not_called()

    async def test_another_users_grant_cannot_be_revoked(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        assert await grants.revoke_grant(str(ObjectId()), issued.grant_id) is False

        assert await _is_live(sessions, issued.grant_id)

    async def test_only_the_named_grant_of_a_user_is_revoked(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        target = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        decoy = await grants.authorize_grant(user_id, "app-two", [READ], "dcr")

        await grants.revoke_grant(user_id, target.grant_id)

        assert await _is_live(sessions, decoy.grant_id)


class TestRefreshReuse:
    async def test_a_replayed_token_revokes_the_grant_and_the_newest_token_dies_with_it(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
        cache: RotationRetryCache,
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        rotated = await grants.rotate(issued.refresh_token.get_secret_value())
        cache.store.clear()
        captured.reset_mock()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token.get_secret_value())

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.REFRESH_REUSE
        with pytest.raises(CredentialRevoked):
            await grants.rotate(rotated.refresh_token)
        assert _events(captured) == [ConnectedAppRevoked(reason="refresh_reuse")]

    async def test_an_unknown_token_revokes_nothing(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(generate_refresh_token())

        assert await _is_live(sessions, issued.grant_id)

    async def test_a_replay_revokes_only_the_grant_that_was_replayed(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, cache: RotationRetryCache
    ) -> None:
        replayed = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        bystander = await grants.authorize_grant(user_id, "app-two", [READ], "dcr")
        await grants.rotate(replayed.refresh_token.get_secret_value())
        await grants.rotate(bystander.refresh_token.get_secret_value())
        cache.store.clear()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(replayed.refresh_token.get_secret_value())

        assert not await _is_live(sessions, replayed.grant_id)
        assert await _is_live(sessions, bystander.grant_id)


class TestRetryGrace:
    async def test_a_retry_of_a_lost_response_gets_the_same_replacement(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        first = await grants.rotate(issued.refresh_token.get_secret_value())
        captured.reset_mock()

        retried = await grants.rotate(issued.refresh_token.get_secret_value())

        assert retried == first
        assert (
            await _credential(sessions, issued.credential_id)
        ).refresh_token_hash == hash_refresh_token(first.refresh_token)
        captured.assert_not_called()

    async def test_the_retry_record_lives_in_the_connected_app_namespace(
        self, user_id: str, cache: RotationRetryCache
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(issued.refresh_token.get_secret_value())

        assert list(cache.store) == [
            f"connectedapp:refreshretry:{hash_refresh_token(issued.refresh_token.get_secret_value())}"
        ]

    async def test_a_rotation_whose_retry_record_was_not_stored_keeps_the_grant_and_its_token(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        cache: RotationRetryCache,
        captured: MagicMock,
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        token = issued.refresh_token.get_secret_value()
        captured.reset_mock()

        with (
            patch.object(cache, "set", AsyncMock(return_value=False)),
            pytest.raises(RetryRecordNotStored),
        ):
            await grants.rotate(token)

        row = await _row(sessions, issued.grant_id)
        assert (row.status, row.revoke_reason) == (ConnectedAppGrantStatus.ACTIVE, None)
        device = await _credential(sessions, issued.credential_id)
        assert device.refresh_token_hash == hash_refresh_token(token)
        captured.assert_not_called()
        assert (await grants.rotate(token)).credential_id == issued.credential_id

    async def test_a_retry_after_a_revoke_is_refused(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(issued.refresh_token.get_secret_value())
        await grants.revoke_grant(user_id, issued.grant_id)

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())


class TestIdleExpiry:
    async def test_a_grant_idle_past_the_limit_refuses_rotation_and_is_revoked_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await _set(
            sessions,
            issued.grant_id,
            last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY - timedelta(seconds=1),
        )
        captured.reset_mock()

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.IDLE
        assert row.revoked_at == NOON
        assert not await _is_live(sessions, issued.grant_id)
        assert _events(captured) == [ConnectedAppRevoked(reason="idle")]

    async def test_a_grant_idle_for_exactly_the_limit_still_rotates_and_is_marked_seen(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await _set(sessions, issued.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY)

        await grants.rotate(issued.refresh_token.get_secret_value())

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.ACTIVE
        assert row.last_seen_at == NOON

    async def test_only_the_idle_grant_of_a_user_expires(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        stale = await grants.authorize_grant(user_id, "stale-app", [READ], "dcr")
        fresh = await grants.authorize_grant(user_id, "fresh-app", [READ], "dcr")
        await _set(
            sessions, stale.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY * 2
        )

        with pytest.raises(CredentialRevoked):
            await grants.rotate(stale.refresh_token.get_secret_value())

        assert await _is_live(sessions, fresh.grant_id)

    async def test_rotating_a_fresh_grant_does_not_expire_a_stale_one(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        stale = await grants.authorize_grant(user_id, "stale-app", [READ], "dcr")
        fresh = await grants.authorize_grant(user_id, "fresh-app", [READ], "dcr")
        await _set(
            sessions, stale.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY * 2
        )

        await grants.rotate(fresh.refresh_token.get_secret_value())

        assert (await _row(sessions, stale.grant_id)).status == ConnectedAppGrantStatus.ACTIVE

    async def test_an_unknown_token_is_not_taken_for_an_idle_grant(self, user_id: str) -> None:
        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(generate_refresh_token())

    async def test_a_grant_idle_past_the_limit_is_neither_listed_nor_read(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        idle = await grants.authorize_grant(user_id, "idle-app", [READ], "dcr")
        edge = await grants.authorize_grant(user_id, "edge-app", [READ], "dcr")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)
        await _set(sessions, edge.grant_id, last_seen_at=NOON - CONNECTED_APP_GRANT_IDLE_EXPIRY)

        assert await _listed(user_id) == [edge.grant_id]
        assert not await _is_live(sessions, idle.grant_id)
        assert await _is_live(sessions, edge.grant_id)

    async def test_disconnecting_an_idle_grant_does_not_record_it_as_the_users_revoke(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        idle = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)
        captured.reset_mock()

        assert await grants.revoke_grant(user_id, idle.grant_id) is False

        assert (await _row(sessions, idle.grant_id)).revoke_reason is None
        captured.assert_not_called()
        with pytest.raises(CredentialRevoked):
            await grants.rotate(idle.refresh_token.get_secret_value())
        assert (await _row(sessions, idle.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE

    async def test_a_replay_on_an_idle_grant_revokes_it_as_idle_not_as_refresh_reuse(
        self,
        sessions: async_sessionmaker[AsyncSession],
        user_id: str,
        captured: MagicMock,
        cache: RotationRetryCache,
    ) -> None:
        idle = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(idle.refresh_token.get_secret_value())
        cache.store.clear()
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)
        captured.reset_mock()

        with pytest.raises(CredentialRevoked):
            await grants.rotate(idle.refresh_token.get_secret_value())

        assert (await _row(sessions, idle.grant_id)).revoke_reason == ConnectedAppRevokeReason.IDLE
        assert _events(captured) == [ConnectedAppRevoked(reason="idle")]

    async def test_removing_a_member_leaves_their_idle_grant_to_expire_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        idle = await grants.authorize_grant(user_id, "idle-app", [READ], "dcr")
        await grants.authorize_grant(user_id, "live-app", [READ], "dcr")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)

        assert await grants.revoke_all_for_removed_member(user_id) == 1

        assert (await _row(sessions, idle.grant_id)).revoke_reason is None


class TestMemberRemoval:
    async def test_every_active_grant_of_the_member_is_revoked_and_no_one_elses(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        mine = [
            await grants.authorize_grant(user_id, "app-one", [READ], "dcr"),
            await grants.authorize_grant(user_id, "app-two", [WRITE], "cimd"),
        ]
        already_gone = await grants.authorize_grant(user_id, "app-three", [READ], "dcr")
        await grants.revoke_grant(user_id, already_gone.grant_id)
        bystander = await grants.authorize_grant(str(ObjectId()), "app-one", [READ], "dcr")
        captured.reset_mock()

        assert await grants.revoke_all_for_removed_member(user_id) == 2

        for issued in mine:
            row = await _row(sessions, issued.grant_id)
            assert row.status == ConnectedAppGrantStatus.REVOKED
            assert row.revoke_reason == ConnectedAppRevokeReason.MEMBER_REMOVED
        gone = await _row(sessions, already_gone.grant_id)
        assert gone.revoke_reason == ConnectedAppRevokeReason.USER
        assert await _is_live(sessions, bystander.grant_id)
        assert _events(captured) == [ConnectedAppRevoked(reason="member_removed")] * 2

    async def test_a_member_with_no_grants_costs_nothing(
        self, user_id: str, captured: MagicMock
    ) -> None:
        assert await grants.revoke_all_for_removed_member(user_id) == 0

        captured.assert_not_called()


class TestReads:
    async def test_the_active_grants_of_a_user_come_newest_first_and_only_theirs(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        older = await grants.authorize_grant(user_id, "a-older", [READ], "dcr")
        newer = await grants.authorize_grant(user_id, "z-newer", [READ], "dcr")
        revoked = await grants.authorize_grant(user_id, "revoked", [READ], "dcr")
        await grants.revoke_grant(user_id, revoked.grant_id)
        await grants.authorize_grant(str(ObjectId()), "theirs", [READ], "dcr")
        await _set(sessions, older.grant_id, created_at=NOON - timedelta(days=2))
        await _set(sessions, newer.grant_id, created_at=NOON - timedelta(days=1))

        listed = await grants.list_connected_apps(user_id)

        assert [app.grant.id for app in listed] == [newer.grant_id, older.grant_id]
        assert [app.client.client_id for app in listed] == ["z-newer", "a-older"]

    async def test_a_device_read_by_id_reflects_its_grant_the_moment_it_changes(
        self, user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        assert await grants.live_credential(issued.grant_id, issued.credential_id) is not None

        await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        reread = await grants.live_credential(issued.grant_id, issued.credential_id)
        assert reread is not None and reread.grant.scopes == [READ, WRITE]
        assert reread.access is ConnectedAppAccess.READ

        await grants.revoke_grant(user_id, issued.grant_id)
        assert await grants.live_credential(issued.grant_id, issued.credential_id) is None

    async def test_an_unknown_device_or_one_under_another_grant_is_not_live(
        self, user_id: str
    ) -> None:
        mine = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        other = await grants.authorize_grant(user_id, "app-two", [READ], "dcr")

        assert await grants.live_credential(mine.grant_id, str(uuid.uuid4())) is None
        assert await grants.live_credential(other.grant_id, mine.credential_id) is None


class TestRefreshTokenLookup:
    async def test_the_current_token_names_its_device_and_grant(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        found = await grants.credential_for_refresh_token(issued.refresh_token.get_secret_value())

        assert found is not None
        assert (found.credential.id, found.grant.id) == (issued.credential_id, issued.grant_id)

    async def test_a_rotated_away_token_still_names_its_device_so_a_replay_reaches_rotate(
        self, user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(issued.refresh_token.get_secret_value())

        found = await grants.credential_for_refresh_token(issued.refresh_token.get_secret_value())

        assert found is not None and found.credential.id == issued.credential_id

    async def test_an_idle_grant_is_still_found_so_rotate_can_record_it_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        idle = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)

        found = await grants.credential_for_refresh_token(idle.refresh_token.get_secret_value())

        assert found is not None and found.grant.id == idle.grant_id

    async def test_a_revoked_grant_a_revoked_device_and_an_unknown_token_name_nothing(
        self, user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)
        device = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        await grants.revoke_credential_by_app(device.credential_id)

        for token in (issued.refresh_token, device.refresh_token):
            assert await grants.credential_for_refresh_token(token.get_secret_value()) is None
        assert await grants.credential_for_refresh_token(generate_refresh_token()) is None


class TestAppRevocation:
    async def test_an_app_revoking_its_only_devices_token_ends_the_grant_as_the_clients_doing(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        captured.reset_mock()

        assert await grants.revoke_credential_by_app(issued.credential_id) is True

        row = await _row(sessions, issued.grant_id)
        assert row.status == ConnectedAppGrantStatus.REVOKED
        assert row.revoke_reason == ConnectedAppRevokeReason.CLIENT
        device = await _credential(sessions, issued.credential_id)
        assert device.status == ConnectedAppGrantStatus.REVOKED
        assert _events(captured) == [ConnectedAppRevoked(reason="client")]
        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())

    async def test_an_app_revoking_its_only_device_ends_its_grant_and_no_other(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        mine = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        other_app = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        other_user = await grants.authorize_grant(str(ObjectId()), CLIENT, [READ], "dcr")

        assert await grants.revoke_credential_by_app(mine.credential_id) is True

        assert (
            await _row(sessions, mine.grant_id)
        ).revoke_reason == ConnectedAppRevokeReason.CLIENT
        assert await _is_live(sessions, other_app.grant_id)
        assert await _is_live(sessions, other_user.grant_id)

    async def test_an_app_revoking_a_device_is_audited_against_its_owner(
        self, user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")

        async with captured_wide_event() as event:
            await grants.revoke_credential_by_app(issued.credential_id)

        assert {
            "msg": "connected app credential revoked",
            "actor": user_id,
            "resource": issued.credential_id,
        } in event["audit"]

    async def test_revoking_one_device_leaves_the_others_and_the_grant(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        phone = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        laptop = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        other_app = await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        captured.reset_mock()

        assert await grants.revoke_credential_by_app(phone.credential_id) is True

        assert await _is_live(sessions, phone.grant_id)
        assert await _is_live(sessions, other_app.grant_id)
        with pytest.raises(CredentialRevoked):
            await grants.rotate(phone.refresh_token.get_secret_value())
        rotated = await grants.rotate(laptop.refresh_token.get_secret_value())
        assert rotated.credential_id == laptop.credential_id
        captured.assert_not_called()

    async def test_revoking_twice_or_an_unknown_device_does_nothing(
        self, user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_credential_by_app(issued.credential_id)
        captured.reset_mock()

        assert await grants.revoke_credential_by_app(issued.credential_id) is False
        assert await grants.revoke_credential_by_app(str(uuid.uuid4())) is False

        captured.assert_not_called()

    async def test_an_app_revoking_the_last_device_of_an_idle_grant_leaves_it_to_expire_as_idle(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        idle = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await _set(sessions, idle.grant_id, last_seen_at=_JUST_PAST_THE_IDLE_LIMIT)
        captured.reset_mock()

        assert await grants.revoke_credential_by_app(idle.credential_id) is True

        assert (await _row(sessions, idle.grant_id)).revoke_reason is None
        captured.assert_not_called()


class TestNarrowing:
    async def test_dropping_write_leaves_a_read_only_grant_with_its_app(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CIMD_CLIENT, [WRITE], "cimd")
        captured.reset_mock()

        narrowed = await grants.narrow_to_read(user_id, issued.grant_id)

        assert narrowed is not None
        assert narrowed.grant.scopes == [READ]
        assert narrowed.client.client_id == CIMD_CLIENT
        assert (await _row(sessions, issued.grant_id)).scopes == [READ]
        assert _events(captured) == [ConnectedAppAccessNarrowed(registration="cimd")]

    async def test_narrowing_makes_every_device_read_only_and_a_later_write_consent_spares_them(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        laptop = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        phone = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        await grants.narrow_to_read(user_id, laptop.grant_id)
        again = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        for device in (laptop, phone):
            assert (await _credential(sessions, device.credential_id)).scopes == [READ]
        assert (await _credential(sessions, again.credential_id)).scopes == [READ, WRITE]
        assert (await _row(sessions, laptop.grant_id)).scopes == [READ, WRITE]

    async def test_narrowing_a_read_only_grant_changes_nothing_and_reports_nothing(
        self, user_id: str, captured: MagicMock
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        captured.reset_mock()

        narrowed = await grants.narrow_to_read(user_id, issued.grant_id)

        assert narrowed is not None and narrowed.grant.scopes == [READ]
        captured.assert_not_called()

    async def test_only_the_owner_narrows_a_live_grant(
        self, sessions: async_sessionmaker[AsyncSession], user_id: str
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        revoked = await grants.authorize_grant(user_id, "app-one", [WRITE], "dcr")
        await grants.revoke_grant(user_id, revoked.grant_id)

        assert await grants.narrow_to_read(str(ObjectId()), issued.grant_id) is None
        assert await grants.narrow_to_read(user_id, revoked.grant_id) is None

        assert (await _row(sessions, issued.grant_id)).scopes == [READ, WRITE]


class TestLiveGrantForApp:
    async def test_the_users_live_grant_to_an_app_is_found_by_client(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        found = await grants.live_grant_for_app(user_id, CLIENT)

        assert found is not None and found.id == issued.grant_id

    async def test_a_live_grant_is_read_by_its_own_id(self, user_id: str) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.authorize_grant(user_id, "app-one", [READ], "dcr")

        found = await grants.get_active_grant(first.grant_id)

        assert found is not None and found.id == first.grant_id

    async def test_a_revoked_grant_or_another_app_is_not_a_live_grant(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)

        assert await grants.live_grant_for_app(user_id, CLIENT) is None
        assert await grants.live_grant_for_app(user_id, "app-one") is None

    async def test_a_live_grant_to_another_app_or_of_another_user_is_not_this_ones(
        self, user_id: str
    ) -> None:
        await grants.authorize_grant(user_id, "app-one", [READ], "dcr")
        await grants.authorize_grant(str(ObjectId()), CLIENT, [READ], "dcr")

        assert await grants.live_grant_for_app(user_id, CLIENT) is None


class _HookFailed(Exception):
    pass


def _recorder(into: list[tuple[str, str]]) -> grants.GrantHook:
    async def record(grant_id: str, user_id: str) -> None:
        into.append((grant_id, user_id))

    return record


async def _failing(grant_id: str, user_id: str) -> None:
    raise _HookFailed(grant_id)


class TestGrantHooks:
    async def test_each_grant_a_revocation_ends_reaches_the_ended_hooks_once(
        self, user_id: str
    ) -> None:
        ended: list[tuple[str, str]] = []
        grants.on_grant_ended(_recorder(ended))
        mine = [
            await grants.authorize_grant(user_id, "app-one", [READ], "dcr"),
            await grants.authorize_grant(user_id, "app-two", [WRITE], "dcr"),
        ]
        bystander = await grants.authorize_grant(str(ObjectId()), "app-one", [READ], "dcr")

        await grants.revoke_all_for_removed_member(user_id)
        await grants.revoke_grant(user_id, mine[0].grant_id)

        assert sorted(ended) == sorted((issued.grant_id, user_id) for issued in mine)
        assert await grants.get_active_grant(bystander.grant_id) is not None

    async def test_a_replayed_refresh_token_ends_its_grant_through_the_hooks(
        self, user_id: str, cache: RotationRetryCache
    ) -> None:
        ended: list[tuple[str, str]] = []
        grants.on_grant_ended(_recorder(ended))
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(issued.refresh_token.get_secret_value())
        cache.store.clear()

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token.get_secret_value())

        assert ended == [(issued.grant_id, user_id)]

    async def test_an_app_revoking_its_last_device_ends_the_grant_through_the_hooks(
        self, user_id: str
    ) -> None:
        """Only the last device's revoke ends the grant, so only it withdraws the grant's asks."""
        ended: list[tuple[str, str]] = []
        grants.on_grant_ended(_recorder(ended))
        phone = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        laptop = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        await grants.revoke_credential_by_app(phone.credential_id)
        assert ended == []

        await grants.revoke_credential_by_app(laptop.credential_id)
        assert ended == [(phone.grant_id, user_id)]

    async def test_an_ended_hook_that_fails_fails_the_revoke_after_it_committed(
        self, user_id: str
    ) -> None:
        grants.on_grant_ended(_failing)
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        with pytest.raises(_HookFailed):
            await grants.revoke_grant(user_id, issued.grant_id)

        assert await grants.get_active_grant(issued.grant_id) is None

    async def test_narrowing_a_live_grant_reaches_the_narrowed_hooks_even_when_already_read(
        self, user_id: str
    ) -> None:
        narrowed: list[tuple[str, str]] = []
        grants.on_grant_narrowed(_recorder(narrowed))
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        revoked = await grants.authorize_grant(user_id, "app-one", [WRITE], "dcr")
        await grants.revoke_grant(user_id, revoked.grant_id)

        await grants.narrow_to_read(user_id, issued.grant_id)
        await grants.narrow_to_read(user_id, issued.grant_id)
        await grants.narrow_to_read(str(ObjectId()), issued.grant_id)
        await grants.narrow_to_read(user_id, revoked.grant_id)

        assert narrowed == [(issued.grant_id, user_id)] * 2

    async def test_a_narrowed_hook_that_fails_fails_the_narrowing_after_it_committed(
        self, user_id: str
    ) -> None:
        grants.on_grant_narrowed(_failing)
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        with pytest.raises(_HookFailed):
            await grants.narrow_to_read(user_id, issued.grant_id)

        reread = await grants.get_active_grant(issued.grant_id)
        assert reread is not None and reread.scopes == [READ]
