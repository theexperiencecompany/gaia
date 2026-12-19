"""Repository for the mobile_devices table: phones linked through Settings → Link mobile."""

from datetime import UTC, datetime

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.identity import MobileDeviceRow
from app.models.device_token_models import PlatformType
from app.models.mobile_device_models import MobileDeviceDocument, MobileDeviceUpdate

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

    async def record_link(
        self,
        *,
        user_id: str,
        device_id: str,
        name: str,
        model: str | None,
        platform: PlatformType,
        os_version: str | None,
    ) -> MobileDeviceDocument:
        """Link the phone, or refresh the row of the same install when it links again."""
        existing = await self._find_one(
            MobileDeviceRow.user_id == user_id, MobileDeviceRow.device_id == device_id
        )
        now = datetime.now(UTC)
        if existing is not None:
            updated = await self._apply_update(
                existing.id,
                MobileDeviceUpdate(name=name, model=model, os_version=os_version, last_seen_at=now),
                MobileDeviceRow.user_id == user_id,
            )
            if updated is not None:
                return updated
        return await self._insert(
            MobileDeviceDocument(
                user_id=user_id,
                device_id=device_id,
                name=name,
                model=model,
                platform=platform,
                os_version=os_version,
                created_at=now,
                last_seen_at=now,
                updated_at=now,
            )
        )


mobile_devices_repository = MobileDevicesRepository()
