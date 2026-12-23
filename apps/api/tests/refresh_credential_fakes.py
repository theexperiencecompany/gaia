"""In-memory RefreshCredentialStores and the device rows they hold, for the rotation policy's hosts in unit tests."""

from datetime import UTC, datetime
from typing import Generic, Protocol, Self, TypeVar

from app.db.unit_of_work import current_unit
from app.models.device_models import DeviceDocument, DeviceStatus
from app.services.refresh_credential import hash_refresh_token

PAIRED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class _StoredCredential(Protocol):
    # Read-only: the store replaces documents with model_copy and never assigns.
    @property
    def id(self) -> str: ...

    @property
    def refresh_token_hash(self) -> str: ...

    @property
    def previous_refresh_token_hash(self) -> str | None: ...

    @property
    def last_seen_at(self) -> datetime | None: ...

    @property
    def is_active(self) -> bool: ...

    def model_copy(self, *, update: dict[str, object] | None = None) -> Self: ...


CredentialT = TypeVar("CredentialT", bound=_StoredCredential)


class InMemoryCredentialStore(Generic[CredentialT]):
    """Holds credentials by id; rotate is the guarded compare-and-set the real repositories run.

    A rotation lands when its unit of work commits, so a unit that raises leaves the row as it was.
    """

    def __init__(self, *credentials: CredentialT) -> None:
        self.rows: dict[str, CredentialT] = {c.id: c for c in credentials}

    async def get(self, credential_id: str) -> CredentialT | None:
        return self.rows.get(credential_id)

    async def rotate(self, current_hash: str, new_hash: str, *, at: datetime) -> CredentialT | None:
        held = await self.find_by_refresh_hash(current_hash)
        if held is None or not held.is_active:
            return None
        rotated = held.model_copy(
            update={
                "previous_refresh_token_hash": current_hash,
                "refresh_token_hash": new_hash,
                "last_seen_at": at,
            }
        )

        async def land() -> None:
            self.rows[held.id] = rotated

        current_unit().after_commit(land)
        return rotated

    async def find_by_refresh_hash(self, token_hash: str) -> CredentialT | None:
        return next((c for c in self.rows.values() if c.refresh_token_hash == token_hash), None)

    async def find_by_previous_hash(self, token_hash: str) -> CredentialT | None:
        return next(
            (c for c in self.rows.values() if c.previous_refresh_token_hash == token_hash), None
        )


def device_document(**fields: object) -> DeviceDocument:
    """Build an active paired device of user u1 that holds the refresh token "old-token"."""
    defaults: dict[str, object] = {
        "id": "dev1",
        "user_id": "u1",
        "name": "Laptop",
        "platform": None,
        "daemon_version": None,
        "client": None,
        "status": DeviceStatus.ACTIVE,
        "refresh_token_hash": hash_refresh_token("old-token"),
        "previous_refresh_token_hash": None,
        "last_seen_at": None,
        "created_at": PAIRED_AT,
        "updated_at": PAIRED_AT,
    }
    return DeviceDocument.model_validate(defaults | fields)


class InMemoryDeviceStore(InMemoryCredentialStore[DeviceDocument]):
    """The bridge_devices repository's rotation and revoke finders, in memory."""

    async def revoke(self, device_id: str, *, user_id: str) -> DeviceDocument | None:
        held = self.rows.get(device_id)
        if held is None or held.user_id != user_id:
            return None
        self.rows[device_id] = held.model_copy(update={"status": DeviceStatus.REVOKED})
        return self.rows[device_id]
