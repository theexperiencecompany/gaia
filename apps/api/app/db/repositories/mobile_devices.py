"""Repository for the mobile_devices table: phones linked through Settings → Link mobile."""

from datetime import UTC, datetime

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.identity import MobileDeviceRow
from app.models.mobile_device_models import (
    MobileDeviceDocument,
    MobileDeviceLink,
    MobileDeviceUpdate,
)

_NEWEST_FIRST = [("last_seen_at", DESCENDING), ("created_at", DESCENDING)]


class MobileDevicesRepository(
    UserScopedPostgresRepository[MobileDeviceDocument, MobileDeviceUpdate]
):
    """Persistence for the phones linked to each web account."""

    table = MobileDeviceRow
    document_model = MobileDeviceDocument
    update_model = MobileDeviceUpdate
    uses_object_id = True

    async def list_devices(self, user_id: str) -> list[MobileDeviceDocument]:
        """Every phone linked to this account, most recently seen first."""
        return await self._find(MobileDeviceRow.user_id == user_id, sort=_NEWEST_FIRST)

    async def get_by_token_hash(self, token_hash: str) -> MobileDeviceDocument | None:
        """Return the linked phone holding this bearer token hash, or None once unlinked."""
        return await self._find_one(MobileDeviceRow.session_token_hash == token_hash)

    async def record_link(self, link: MobileDeviceLink) -> tuple[MobileDeviceDocument, bool]:
        """Link the phone (or refresh the same install) and rotate its bearer token.

        Returns the stored device and whether a new row was created.
        """
        existing = await self._find_one(
            MobileDeviceRow.user_id == link.user_id,
            MobileDeviceRow.device_id == link.device_id,
        )
        now = datetime.now(UTC)
        if existing is not None:
            updated = await self._apply_update(
                existing.id,
                MobileDeviceUpdate(
                    name=link.name,
                    model=link.model,
                    os_version=link.os_version,
                    last_seen_at=now,
                    session_token_hash=link.token_hash,
                ),
                MobileDeviceRow.user_id == link.user_id,
            )
            if updated is not None:
                return updated, False
        stored = await self._insert(
            MobileDeviceDocument(
                user_id=link.user_id,
                device_id=link.device_id,
                name=link.name,
                model=link.model,
                platform=link.platform,
                os_version=link.os_version,
                created_at=now,
                last_seen_at=now,
                updated_at=now,
                session_token_hash=link.token_hash,
            )
        )
        return stored, True


mobile_devices_repository = MobileDevicesRepository()
