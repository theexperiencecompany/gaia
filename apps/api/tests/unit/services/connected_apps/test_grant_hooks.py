"""Grant hooks and the live read by id: what reaches the ledger when a grant ends or loses write."""

from datetime import UTC, datetime

import fakeredis.aioredis
import pytest

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.unit_of_work import AfterCommitError
from app.models.connected_app_models import ConnectedAppScope
from app.services.connected_apps import grants
from app.services.refresh_credential import InvalidRefreshToken
from shared.py.ids import new_object_id
from tests.connected_app_fakes import (
    InMemoryConnectedAppClients,
    InMemoryConnectedAppGrants,
    client_row,
    forget_retry_records,
)

pytestmark = pytest.mark.unit

CLIENT = "claude-desktop"
OTHER = "app-one"
SECOND = "app-two"
READ = ConnectedAppScope.READ
WRITE = ConnectedAppScope.WRITE

Calls = list[tuple[str, str]]


@pytest.fixture(autouse=True)
def registered_apps(client_store: InMemoryConnectedAppClients) -> None:
    client_store.add(*(client_row(client_id) for client_id in (CLIENT, OTHER, SECOND)))


class _HookFailed(Exception):
    pass


def _recorder(into: Calls) -> grants.GrantHook:
    async def record(grant_id: str, user_id: str) -> None:
        into.append((grant_id, user_id))

    return record


async def _failing(grant_id: str, user_id: str) -> None:
    raise _HookFailed(grant_id)


class TestActiveGrant:
    async def test_a_live_grant_is_read_by_its_own_id(self, user_id: str) -> None:
        first = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.authorize_grant(user_id, OTHER, [READ], "dcr")

        found = await grants.get_active_grant(first.grant_id)

        assert found is not None and found.id == first.grant_id

    async def test_a_grant_last_seen_exactly_one_idle_window_ago_is_still_active(
        self, user_id: str, grant_store: InMemoryConnectedAppGrants
    ) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        grant_store.rows[issued.grant_id] = grant_store.rows[issued.grant_id].model_copy(
            update={"last_seen_at": datetime.now(UTC) - CONNECTED_APP_GRANT_IDLE_EXPIRY}
        )

        assert await grants.get_active_grant(issued.grant_id) is not None

    async def test_a_revoked_or_unknown_grant_is_not_active(self, user_id: str) -> None:
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.revoke_grant(user_id, issued.grant_id)

        assert await grants.get_active_grant(issued.grant_id) is None
        assert await grants.get_active_grant(new_object_id()) is None


class TestEndedHooks:
    async def test_each_grant_a_revocation_ends_reaches_the_ended_hooks_once(
        self, user_id: str
    ) -> None:
        ended: Calls = []
        grants.on_grant_ended(_recorder(ended))
        mine = [
            await grants.authorize_grant(user_id, OTHER, [READ], "dcr"),
            await grants.authorize_grant(user_id, SECOND, [WRITE], "dcr"),
        ]
        bystander = await grants.authorize_grant(new_object_id(), OTHER, [READ], "dcr")

        await grants.revoke_all_for_removed_member(user_id)
        await grants.revoke_grant(user_id, mine[0].grant_id)

        assert sorted(ended) == sorted((issued.grant_id, user_id) for issued in mine)
        assert await grants.get_active_grant(bystander.grant_id) is not None

    async def test_a_replayed_refresh_token_ends_its_grant_through_the_hooks(
        self, user_id: str, fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        ended: Calls = []
        grants.on_grant_ended(_recorder(ended))
        issued = await grants.authorize_grant(user_id, CLIENT, [READ], "dcr")
        await grants.rotate(issued.refresh_token.get_secret_value())
        await forget_retry_records(fake_redis)

        with pytest.raises(InvalidRefreshToken):
            await grants.rotate(issued.refresh_token.get_secret_value())

        assert ended == [(issued.grant_id, user_id)]

    async def test_an_app_revoking_its_last_device_ends_the_grant_through_the_hooks(
        self, user_id: str
    ) -> None:
        ended: Calls = []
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

        with pytest.raises(AfterCommitError) as failed:
            await grants.revoke_grant(user_id, issued.grant_id)

        assert failed.group_contains(_HookFailed)
        assert await grants.get_active_grant(issued.grant_id) is None


class TestNarrowedHooks:
    async def test_narrowing_a_live_grant_reaches_the_hooks_even_when_already_read(
        self, user_id: str
    ) -> None:
        narrowed: Calls = []
        grants.on_grant_narrowed(_recorder(narrowed))
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")
        revoked = await grants.authorize_grant(user_id, OTHER, [WRITE], "dcr")
        await grants.revoke_grant(user_id, revoked.grant_id)

        await grants.narrow_to_read(user_id, issued.grant_id)
        await grants.narrow_to_read(user_id, issued.grant_id)
        await grants.narrow_to_read(new_object_id(), issued.grant_id)
        await grants.narrow_to_read(user_id, revoked.grant_id)

        assert narrowed == [(issued.grant_id, user_id)] * 2

    async def test_a_narrowed_hook_that_fails_fails_the_narrowing_after_it_committed(
        self, user_id: str
    ) -> None:
        grants.on_grant_narrowed(_failing)
        issued = await grants.authorize_grant(user_id, CLIENT, [WRITE], "dcr")

        with pytest.raises(AfterCommitError) as failed:
            await grants.narrow_to_read(user_id, issued.grant_id)

        assert failed.group_contains(_HookFailed)
        held = await grants.get_active_grant(issued.grant_id)
        assert held is not None and held.scopes == [READ]
