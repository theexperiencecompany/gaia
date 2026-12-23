"""In-memory connected-app repositories: the finders the services call, with the predicates the SQL applies."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Final
from unittest.mock import patch
from zoneinfo import ZoneInfo

import fakeredis.aioredis
from mcp.shared.auth import OAuthClientMetadata

from app.config.connected_apps import authorization_server_addresses
from app.config.settings import settings
from app.constants.connected_apps import CONNECTED_APP_REFRESH_RETRY_PREFIX
from app.models.connected_app_models import (
    ConnectedAppClientDocument,
    ConnectedAppCredentialDocument,
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)
from shared.py.ids import new_object_id
from tests.refresh_credential_fakes import InMemoryCredentialStore

NOON_UTC: Final = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
#: A host three hours east of UTC: a naive reading of the clock is local, whatever the test machine's zone.
UTC_PLUS_THREE: Final = ZoneInfo("Europe/Moscow")


def client_row(client_id: str, **metadata: object) -> ConnectedAppClientDocument:
    """Build a registered app with a placeholder redirect, as the registry would store it."""
    now = datetime.now(UTC)
    fields: dict[str, object] = {"redirect_uris": ["https://app.example/callback"], **metadata}
    return ConnectedAppClientDocument(
        client_id=client_id,
        client_metadata=OAuthClientMetadata.model_validate(fields),
        client_id_issued_at=now,
        refreshed_at=now,
    )


async def forget_retry_records(redis: fakeredis.aioredis.FakeRedis) -> None:
    """Drop every rotation retry record, as if the grace window had passed; access tokens stay."""
    keys = await redis.keys(f"{CONNECTED_APP_REFRESH_RETRY_PREFIX}*")
    if keys:
        await redis.delete(*keys)


class InMemoryConnectedAppGrants:
    """connected_app_grants by id; every revoke touches only ACTIVE grants, as GRANT_IS_ACTIVE does."""

    def __init__(self) -> None:
        self.rows: dict[str, ConnectedAppGrantDocument] = {}

    def _end(
        self,
        reason: ConnectedAppRevokeReason,
        at: datetime,
        matches: Callable[[ConnectedAppGrantDocument], bool],
    ) -> list[ConnectedAppGrantDocument]:
        ended: list[ConnectedAppGrantDocument] = []
        for grant in list(self.rows.values()):
            if grant.is_active and matches(grant):
                self.rows[grant.id] = grant.model_copy(
                    update={
                        "status": ConnectedAppGrantStatus.REVOKED,
                        "revoked_at": at,
                        "revoke_reason": reason,
                    }
                )
                ended.append(self.rows[grant.id])
        return ended

    def _one(self, ended: list[ConnectedAppGrantDocument]) -> ConnectedAppGrantDocument | None:
        return ended[0] if ended else None

    async def revoke_seen_since(
        self,
        user_id: str,
        *,
        seen_since: datetime,
        reason: ConnectedAppRevokeReason,
        at: datetime,
    ) -> list[ConnectedAppGrantDocument]:
        return self._end(
            reason, at, lambda g: g.user_id == user_id and g.last_seen_at >= seen_since
        )

    async def revoke_idle_for_app(
        self, user_id: str, client_id: str, *, seen_before: datetime, at: datetime
    ) -> list[ConnectedAppGrantDocument]:
        return self._end(
            ConnectedAppRevokeReason.IDLE,
            at,
            lambda g: (
                g.user_id == user_id and g.client_id == client_id and g.last_seen_at < seen_before
            ),
        )

    async def revoke_if_idle(
        self, grant_id: str, *, seen_before: datetime, at: datetime
    ) -> ConnectedAppGrantDocument | None:
        return self._one(
            self._end(
                ConnectedAppRevokeReason.IDLE,
                at,
                lambda g: g.id == grant_id and g.last_seen_at < seen_before,
            )
        )

    async def revoke_live(
        self,
        grant_id: str,
        *,
        reason: ConnectedAppRevokeReason,
        seen_since: datetime,
        at: datetime,
        user_id: str | None = None,
    ) -> ConnectedAppGrantDocument | None:
        return self._one(
            self._end(
                reason,
                at,
                lambda g: (
                    g.id == grant_id
                    and g.last_seen_at >= seen_since
                    and (user_id is None or g.user_id == user_id)
                ),
            )
        )

    async def revoke_on_replay(
        self, grant_id: str, *, at: datetime
    ) -> ConnectedAppGrantDocument | None:
        return self._one(
            self._end(ConnectedAppRevokeReason.REFRESH_REUSE, at, lambda g: g.id == grant_id)
        )

    def _active_for_app(self, user_id: str, client_id: str) -> ConnectedAppGrantDocument | None:
        return next(
            (
                g
                for g in self.rows.values()
                if g.is_active and g.user_id == user_id and g.client_id == client_id
            ),
            None,
        )

    async def lock(self, grant_id: str) -> ConnectedAppGrantDocument | None:
        return self.rows.get(grant_id)

    async def upsert_active(
        self, grant: ConnectedAppGrantDocument
    ) -> tuple[ConnectedAppGrantDocument, bool]:
        held = self._active_for_app(grant.user_id, grant.client_id)
        if held is None:
            self.rows[grant.id] = grant
            return grant, True
        widened = held.model_copy(
            update={
                "scopes": sorted({*held.scopes, *grant.scopes}),
                "last_seen_at": grant.last_seen_at,
            }
        )
        self.rows[held.id] = widened
        return widened, False

    async def live_for_user(
        self,
        user_id: str,
        *,
        seen_since: datetime,
        grant_id: str | None = None,
        client_id: str | None = None,
    ) -> list[ConnectedAppGrantDocument]:
        live = [
            g
            for g in self.rows.values()
            if g.user_id == user_id
            and g.is_active
            and g.last_seen_at >= seen_since
            and (grant_id is None or g.id == grant_id)
            and (client_id is None or g.client_id == client_id)
        ]
        return sorted(live, key=lambda g: g.created_at, reverse=True)

    async def touch(self, grant_id: str, at: datetime) -> None:
        held = self.rows.get(grant_id)
        if held is not None:
            self.rows[grant_id] = held.model_copy(update={"last_seen_at": at})

    async def set_scopes(
        self, grant_id: str, scopes: list[ConnectedAppScope]
    ) -> ConnectedAppGrantDocument | None:
        held = self.rows.get(grant_id)
        if held is None or not held.is_active:
            return None
        self.rows[grant_id] = held.model_copy(update={"scopes": scopes})
        return self.rows[grant_id]

    async def get_any(self, grant_id: str) -> ConnectedAppGrantDocument | None:
        return self.rows.get(grant_id)


class InMemoryConnectedAppCredentials(InMemoryCredentialStore[ConnectedAppCredentialDocument]):
    """connected_app_credentials: the shared rotation store plus the per-device writes grants.py makes."""

    async def create(
        self, credential: ConnectedAppCredentialDocument
    ) -> ConnectedAppCredentialDocument:
        stored = credential.model_copy(update={"id": credential.id or new_object_id()})
        self.rows[stored.id] = stored
        return stored

    async def revoke(self, credential_id: str) -> ConnectedAppCredentialDocument | None:
        held = self.rows.get(credential_id)
        if held is None or not held.is_active:
            return None
        self.rows[credential_id] = held.model_copy(
            update={"status": ConnectedAppGrantStatus.REVOKED}
        )
        return self.rows[credential_id]

    async def has_active_under(self, grant_id: str) -> bool:
        return any(c.grant_id == grant_id and c.is_active for c in self.rows.values())

    async def narrow_all_under(self, grant_id: str, scopes: list[ConnectedAppScope]) -> int:
        under = [c for c in self.rows.values() if c.grant_id == grant_id]
        for credential in under:
            self.rows[credential.id] = credential.model_copy(update={"scopes": scopes})
        return len(under)


class InMemoryConnectedAppClients:
    """connected_app_clients by client_id; prune spares an app any ACTIVE grant still names."""

    def __init__(self, grants: InMemoryConnectedAppGrants) -> None:
        self.rows: dict[str, ConnectedAppClientDocument] = {}
        self._grants = grants

    def add(self, *clients: ConnectedAppClientDocument) -> None:
        self.rows.update((client.client_id, client) for client in clients)

    async def get(self, client_id: str) -> ConnectedAppClientDocument | None:
        return self.rows.get(client_id)

    async def store(self, client: ConnectedAppClientDocument) -> ConnectedAppClientDocument:
        held = self.rows.get(client.client_id)
        stored = (
            client
            if held is None
            else client.model_copy(update={"client_id_issued_at": held.client_id_issued_at})
        )
        self.rows[client.client_id] = stored
        return stored

    async def prune_unused(self, refreshed_before: datetime) -> list[str]:
        granted = {g.client_id for g in self._grants.rows.values() if g.is_active}
        pruned = [
            client_id
            for client_id, client in self.rows.items()
            if client.refreshed_at < refreshed_before and client_id not in granted
        ]
        for client_id in pruned:
            del self.rows[client_id]
        return pruned


@contextmanager
def serving_at(host: str) -> Generator[None]:
    """Serve the app at host, with the connected-apps addresses cached from it rebuilt on entry and exit."""
    with patch.object(settings, "HOST", host):
        authorization_server_addresses.cache_clear()
        try:
            yield
        finally:
            authorization_server_addresses.cache_clear()
