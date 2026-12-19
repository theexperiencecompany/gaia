"""Connected-app device credentials and registered apps on real Postgres."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from mcp.shared.auth import OAuthClientMetadata
import pytest
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.connected_app_clients import ConnectedAppClientsRepository
from app.db.repositories.connected_app_credentials import ConnectedAppCredentialsRepository
from app.db.repositories.connected_app_grants import ConnectedAppGrantsRepository
from app.db.repositories.users import UserRepository
from app.models.connected_app_models import (
    ConnectedAppClientDocument,
    ConnectedAppCredentialDocument,
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)

USER = "6812f0b3c9a14e2b7d5a91cc"
APP = "https://claude.ai/oauth/client-metadata.json"
DCR_APP = "5b1f0c1e-2d4a-4c8e-9b7a-3f6d2e1a0c9b"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
RETENTION_CUTOFF = NOW - timedelta(days=30)

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def grant(make_user: MakeUser) -> ConnectedAppGrantDocument:
    await make_user(USER)
    return await ConnectedAppGrantsRepository().create(
        ConnectedAppGrantDocument(
            user_id=USER,
            client_id=APP,
            scopes=[ConnectedAppScope.READ, ConnectedAppScope.WRITE],
            last_seen_at=NOW,
        )
    )


async def _second_grant() -> ConnectedAppGrantDocument:
    return await ConnectedAppGrantsRepository().create(
        ConnectedAppGrantDocument(
            user_id=USER, client_id=DCR_APP, scopes=[ConnectedAppScope.READ], last_seen_at=NOW
        )
    )


def _credential(grant_id: str, token_hash: str) -> ConnectedAppCredentialDocument:
    return ConnectedAppCredentialDocument(
        grant_id=grant_id,
        user_id=USER,
        scopes=[ConnectedAppScope.READ, ConnectedAppScope.WRITE],
        refresh_token_hash=token_hash,
        last_seen_at=NOW,
    )


def _client(client_id: str, refreshed_at: datetime) -> ConnectedAppClientDocument:
    return ConnectedAppClientDocument(
        client_id=client_id,
        client_metadata=OAuthClientMetadata.model_validate(
            {"redirect_uris": ["https://app.example/callback"]}
        ),
        client_id_issued_at=refreshed_at,
        refreshed_at=refreshed_at,
    )


class TestCredentials:
    async def test_rotation_moves_the_hash_and_keeps_the_old_one_as_previous(self, grant):
        repo = ConnectedAppCredentialsRepository()
        stored = await repo.create(_credential(grant.id, "a" * 64))

        rotated = await repo.rotate("a" * 64, "b" * 64, at=NOW + timedelta(minutes=5))

        assert rotated is not None and rotated.id == stored.id
        assert (await repo.find_by_refresh_hash("b" * 64)).id == stored.id
        assert (await repo.find_by_previous_hash("a" * 64)).id == stored.id
        assert await repo.find_by_refresh_hash("a" * 64) is None

    async def test_rotation_records_the_devices_last_use(self, grant):
        repo = ConnectedAppCredentialsRepository()
        await repo.create(_credential(grant.id, "a" * 64))
        later = NOW + timedelta(minutes=5)

        rotated = await repo.rotate("a" * 64, "b" * 64, at=later)

        assert rotated is not None and rotated.last_seen_at == later

    async def test_an_already_rotated_or_revoked_hash_does_not_rotate(self, grant):
        repo = ConnectedAppCredentialsRepository()
        stored = await repo.create(_credential(grant.id, "a" * 64))
        await repo.rotate("a" * 64, "b" * 64, at=NOW)

        assert await repo.rotate("a" * 64, "c" * 64, at=NOW) is None
        await repo.revoke(stored.id)
        assert await repo.rotate("b" * 64, "c" * 64, at=NOW) is None

    async def test_revoking_ends_one_credential_once(self, grant):
        repo = ConnectedAppCredentialsRepository()
        stored = await repo.create(_credential(grant.id, "a" * 64))

        assert (await repo.revoke(stored.id)).status is ConnectedAppGrantStatus.REVOKED
        assert await repo.revoke(stored.id) is None
        assert not await repo.has_active_under(grant.id)

    async def test_a_grant_holds_an_active_device_until_its_own_last_one_is_revoked(self, grant):
        repo = ConnectedAppCredentialsRepository()
        stored = await repo.create(_credential(grant.id, "a" * 64))
        other = await _second_grant()
        await repo.create(_credential(other.id, "b" * 64))

        assert await repo.has_active_under(grant.id)
        await repo.revoke(stored.id)
        assert not await repo.has_active_under(grant.id)
        assert await repo.has_active_under(other.id)

    async def test_narrowing_leaves_another_grants_devices_alone(self, grant):
        repo = ConnectedAppCredentialsRepository()
        await repo.create(_credential(grant.id, "a" * 64))
        other = await _second_grant()
        await repo.create(_credential(other.id, "b" * 64))

        assert await repo.narrow_all_under(grant.id, [ConnectedAppScope.READ]) == 1
        untouched = await repo.find_by_refresh_hash("b" * 64)
        assert untouched.scopes == [ConnectedAppScope.READ, ConnectedAppScope.WRITE]

    async def test_narrowing_sets_every_device_of_the_grant(self, grant):
        repo = ConnectedAppCredentialsRepository()
        await repo.create(_credential(grant.id, "a" * 64))
        await repo.create(_credential(grant.id, "b" * 64))

        assert await repo.narrow_all_under(grant.id, [ConnectedAppScope.READ]) == 2
        for token_hash in ("a" * 64, "b" * 64):
            narrowed = await repo.find_by_refresh_hash(token_hash)
            assert narrowed.scopes == [ConnectedAppScope.READ]

    async def test_deleting_the_user_deletes_their_credentials(self, grant):
        repo = ConnectedAppCredentialsRepository()
        stored = await repo.create(_credential(grant.id, "a" * 64))

        await UserRepository().delete(USER)

        assert await repo.get(stored.id) is None


class TestClients:
    async def test_storing_again_keeps_the_first_issue_time(self):
        repo = ConnectedAppClientsRepository()
        first = await repo.store(_client(DCR_APP, NOW - timedelta(days=1)))

        again = await repo.store(_client(DCR_APP, NOW))

        assert again.client_id_issued_at == first.client_id_issued_at
        assert again.refreshed_at == NOW
        assert await repo.is_fresh(DCR_APP, NOW - timedelta(minutes=1))

    async def test_freshness_is_the_named_apps_own_refresh_strictly_after_the_cutoff(self):
        repo = ConnectedAppClientsRepository()
        cutoff = NOW - timedelta(hours=1)
        await repo.store(_client(APP, cutoff))
        await repo.store(_client(DCR_APP, NOW))

        assert not await repo.is_fresh(APP, cutoff)
        assert await repo.is_fresh(DCR_APP, cutoff)

    async def test_an_app_refreshed_exactly_at_the_retention_cutoff_is_kept(self):
        repo = ConnectedAppClientsRepository()
        await repo.store(_client(DCR_APP, RETENTION_CUTOFF))

        assert await repo.prune_unused(RETENTION_CUTOFF) == []

    async def test_pruning_keeps_apps_with_an_active_grant_or_a_recent_refresh(self, grant):
        repo = ConnectedAppClientsRepository()
        stale = RETENTION_CUTOFF - timedelta(days=1)
        await repo.store(_client(APP, stale))
        await repo.store(_client(DCR_APP, stale))
        await repo.store(_client("6f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b", NOW))

        assert await repo.prune_unused(RETENTION_CUTOFF) == [DCR_APP]

    async def test_an_app_whose_grant_was_revoked_is_pruned(self, grant):
        repo = ConnectedAppClientsRepository()
        await repo.store(_client(APP, RETENTION_CUTOFF - timedelta(days=1)))
        await ConnectedAppGrantsRepository().revoke_on_replay(grant.id, at=NOW)

        assert await repo.prune_unused(RETENTION_CUTOFF) == [APP]
        revoked = await ConnectedAppGrantsRepository().get(grant.id, user_id=USER)
        assert revoked.revoke_reason is ConnectedAppRevokeReason.REFRESH_REUSE
