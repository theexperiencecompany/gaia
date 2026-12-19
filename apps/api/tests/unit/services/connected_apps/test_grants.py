"""Ending a removed member's connected-app grants: who is revoked, and what is reported after the commit."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call, patch

import fakeredis.aioredis
import pytest
import time_machine

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from app.services.connected_apps import grants
from app.services.connected_apps.grants import IssuedGrant, revoke_all_for_removed_member
from app.services.refresh_credential import CredentialRevoked, InvalidRefreshToken
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppAuthorized, ConnectedAppRevoked
from shared.py.ids import new_object_id
from tests.connected_app_fakes import (
    InMemoryConnectedAppClients,
    InMemoryConnectedAppGrants,
    client_row,
    forget_retry_records,
)

pytestmark = pytest.mark.unit

MODULE = "app.services.connected_apps.grants"
USER = "6812f0b3c9a14e2b7d5a91cc"
APP = "https://claude.ai/oauth/client-metadata.json"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _revoked(grant_id: str) -> ConnectedAppGrantDocument:
    return ConnectedAppGrantDocument(
        id=grant_id,
        user_id=USER,
        client_id="https://claude.ai/oauth/client-metadata.json",
        scopes=[ConnectedAppScope.READ],
        status=ConnectedAppGrantStatus.REVOKED,
        last_seen_at=NOW - timedelta(days=1),
        revoked_at=NOW,
        revoke_reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
    )


@pytest.fixture(autouse=True)
def _frozen_clock() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.fixture
def repository() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.connected_app_grant_repository") as repo:
        repo.revoke_seen_since = AsyncMock(
            return_value=[
                _revoked("6812f0b3c9a14e2b7d5a9100"),
                _revoked("6812f0b3c9a14e2b7d5a9101"),
            ]
        )
        yield repo


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch(f"{MODULE}.capture") as captured:
        yield captured


class TestRevokeAllForRemovedMember:
    async def test_revokes_the_members_grants_used_within_the_idle_window(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        assert await revoke_all_for_removed_member(USER) == 2

        repository.revoke_seen_since.assert_awaited_once_with(
            USER,
            seen_since=NOW - CONNECTED_APP_GRANT_IDLE_EXPIRY,
            reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
            at=NOW,
        )

    async def test_each_revoked_grant_is_captured_once_after_the_commit(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        await revoke_all_for_removed_member(USER)

        assert capture.call_count == 2
        capture.assert_called_with(UserId(USER), ConnectedAppRevoked(reason="member_removed"))

    async def test_nothing_is_captured_when_no_grant_was_live(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        repository.revoke_seen_since.return_value = []

        assert await revoke_all_for_removed_member(USER) == 0
        capture.assert_not_called()

    async def test_nothing_is_captured_when_the_revoke_fails(
        self, repository: MagicMock, capture: MagicMock
    ) -> None:
        repository.revoke_seen_since.side_effect = RuntimeError("postgres down")

        with pytest.raises(RuntimeError):
            await revoke_all_for_removed_member(USER)
        capture.assert_not_called()


OTHER_APP = "https://chatgpt.com/oauth/client-metadata.json"


@pytest.fixture
def apps(client_store: InMemoryConnectedAppClients) -> None:
    client_store.add(client_row(APP), client_row(OTHER_APP))


async def _connect(user_id: str, app: str = APP) -> IssuedGrant:
    return await grants.authorize_grant(
        user_id, app, [ConnectedAppScope.READ, ConnectedAppScope.WRITE], "cimd"
    )


def _idle(store: InMemoryConnectedAppGrants, grant_id: str) -> None:
    held = store.rows[grant_id]
    store.rows[grant_id] = held.model_copy(
        update={
            "last_seen_at": datetime.now(UTC)
            - CONNECTED_APP_GRANT_IDLE_EXPIRY
            - timedelta(seconds=1)
        }
    )


@pytest.mark.usefixtures("apps")
class TestAuthorizeGrant:
    async def test_consenting_to_an_app_whose_grant_went_idle_revokes_it_and_issues_a_new_one(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants, capture: MagicMock
    ) -> None:
        idle = await _connect(user_id)
        _idle(grant_store, idle.grant_id)
        other_user = await _connect(new_object_id())
        _idle(grant_store, other_user.grant_id)
        other_app = await _connect(user_id, OTHER_APP)
        _idle(grant_store, other_app.grant_id)

        fresh = await _connect(user_id)

        assert fresh.grant_id != idle.grant_id
        ended = grant_store.rows[idle.grant_id]
        assert (ended.revoke_reason, ended.revoked_at) == (
            ConnectedAppRevokeReason.IDLE,
            datetime.now(UTC),
        )
        assert grant_store.rows[other_user.grant_id].is_active
        assert grant_store.rows[other_app.grant_id].is_active
        capture.assert_any_call(UserId(user_id), ConnectedAppRevoked(reason="idle"))

    async def test_a_second_consent_is_reported_as_a_reauthorization(
        self, user_id: str, capture: MagicMock
    ) -> None:
        await _connect(user_id)
        await _connect(user_id)

        assert capture.call_args_list == [
            call(
                UserId(user_id),
                ConnectedAppAuthorized(
                    registration="cimd", access="read_write", reauthorized=False
                ),
            ),
            call(
                UserId(user_id),
                ConnectedAppAuthorized(registration="cimd", access="read_write", reauthorized=True),
            ),
        ]


@pytest.mark.usefixtures("apps")
class TestRotate:
    async def test_an_unknown_token_is_invalid(self) -> None:
        with pytest.raises(InvalidRefreshToken):
            await grants.rotate("never-issued")

    async def test_a_refresh_moves_the_grants_last_use(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants
    ) -> None:
        issued = await _connect(user_id)
        earlier = datetime.now(UTC) - timedelta(days=1)
        grant_store.rows[issued.grant_id] = grant_store.rows[issued.grant_id].model_copy(
            update={"last_seen_at": earlier}
        )

        await grants.rotate(issued.refresh_token.get_secret_value())

        assert grant_store.rows[issued.grant_id].last_seen_at == datetime.now(UTC)

    async def test_refreshing_an_idle_grant_revokes_it_as_idle(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants, capture: MagicMock
    ) -> None:
        issued = await _connect(user_id)
        _idle(grant_store, issued.grant_id)

        with pytest.raises(CredentialRevoked):
            await grants.rotate(issued.refresh_token.get_secret_value())

        ended = grant_store.rows[issued.grant_id]
        assert (ended.revoke_reason, ended.revoked_at) == (
            ConnectedAppRevokeReason.IDLE,
            datetime.now(UTC),
        )
        capture.assert_called_with(UserId(user_id), ConnectedAppRevoked(reason="idle"))

    async def test_the_previous_token_of_a_disconnected_app_is_revoked_not_a_replay(
        self, user_id: str, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        issued = await _connect(user_id)
        previous = issued.refresh_token.get_secret_value()
        await grants.rotate(previous)
        await forget_retry_records(fake_redis)
        await grants.revoke_grant(user_id, issued.grant_id)

        with pytest.raises(CredentialRevoked):
            await grants.rotate(previous)

    async def test_a_replay_revokes_the_grant_now_and_reports_it(
        self,
        user_id: str,
        grant_store: InMemoryConnectedAppGrants,
        fake_redis: fakeredis.aioredis.FakeRedis,
        capture: MagicMock,
    ) -> None:
        issued = await _connect(user_id)
        previous = issued.refresh_token.get_secret_value()
        await grants.rotate(previous)
        await forget_retry_records(fake_redis)

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(previous)

        ended = grant_store.rows[issued.grant_id]
        assert (ended.revoke_reason, ended.revoked_at) == (
            ConnectedAppRevokeReason.REFRESH_REUSE,
            datetime.now(UTC),
        )
        capture.assert_called_with(UserId(user_id), ConnectedAppRevoked(reason="refresh_reuse"))


@pytest.mark.usefixtures("apps")
class TestRevokeGrant:
    async def test_the_user_disconnects_their_app_now_and_it_is_reported(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants, capture: MagicMock
    ) -> None:
        issued = await _connect(user_id)

        assert await grants.revoke_grant(user_id, issued.grant_id)

        ended = grant_store.rows[issued.grant_id]
        assert (ended.revoke_reason, ended.revoked_at) == (
            ConnectedAppRevokeReason.USER,
            datetime.now(UTC),
        )
        capture.assert_called_with(UserId(user_id), ConnectedAppRevoked(reason="user"))

    async def test_another_user_cannot_disconnect_it(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants
    ) -> None:
        issued = await _connect(user_id)

        assert not await grants.revoke_grant(new_object_id(), issued.grant_id)
        assert grant_store.rows[issued.grant_id].is_active


@pytest.mark.usefixtures("apps")
class TestReads:
    async def test_a_disconnected_apps_token_loads_nothing(self, user_id: str) -> None:
        issued = await _connect(user_id)
        await grants.revoke_grant(user_id, issued.grant_id)

        assert (
            await grants.credential_for_refresh_token(issued.refresh_token.get_secret_value())
            is None
        )

    async def test_a_credential_reads_back_only_under_its_own_live_grant(
        self, user_id: str
    ) -> None:
        first = await _connect(user_id)
        second = await _connect(user_id, OTHER_APP)

        held = await grants.live_credential(second.grant_id, second.credential_id)

        assert held is not None and held.grant.id == second.grant_id
        assert await grants.live_credential(first.grant_id, second.credential_id) is None

    async def test_a_revoked_credential_reads_back_as_nothing(self, user_id: str) -> None:
        issued = await _connect(user_id)
        await grants.revoke_credential_by_app(issued.credential_id)

        assert await grants.live_credential(issued.grant_id, issued.credential_id) is None

    async def test_the_live_grant_for_an_app_is_that_apps(self, user_id: str) -> None:
        await _connect(user_id)
        second = await _connect(user_id, OTHER_APP)

        live = await grants.live_grant_for_app(user_id, OTHER_APP)

        assert live is not None and live.id == second.grant_id


@pytest.mark.usefixtures("apps")
class TestRevokeCredentialByApp:
    async def test_an_unknown_credential_is_not_revoked(self) -> None:
        assert not await grants.revoke_credential_by_app(new_object_id())

    async def test_a_credential_is_revoked_once(self, user_id: str) -> None:
        issued = await _connect(user_id)

        assert await grants.revoke_credential_by_app(issued.credential_id)
        assert not await grants.revoke_credential_by_app(issued.credential_id)

    async def test_the_last_devices_revocation_ends_the_grant_now_as_the_apps_doing(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants, capture: MagicMock
    ) -> None:
        issued = await _connect(user_id)

        await grants.revoke_credential_by_app(issued.credential_id)

        ended = grant_store.rows[issued.grant_id]
        assert (ended.revoke_reason, ended.revoked_at) == (
            ConnectedAppRevokeReason.CLIENT,
            datetime.now(UTC),
        )
        capture.assert_called_with(UserId(user_id), ConnectedAppRevoked(reason="client"))


@pytest.mark.usefixtures("apps")
class TestNarrowToRead:
    async def test_it_narrows_only_the_grant_it_names_and_returns_it_with_its_app(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants
    ) -> None:
        first = await _connect(user_id)
        second = await _connect(user_id, OTHER_APP)

        narrowed = await grants.narrow_to_read(user_id, second.grant_id)

        assert narrowed is not None
        assert (narrowed.grant.id, narrowed.grant.scopes, narrowed.client.client_id) == (
            second.grant_id,
            [ConnectedAppScope.READ],
            OTHER_APP,
        )
        assert ConnectedAppScope.WRITE in grant_store.rows[first.grant_id].scopes
