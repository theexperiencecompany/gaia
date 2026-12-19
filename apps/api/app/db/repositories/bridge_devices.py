"""Repository for the bridge_devices table: the refresh-credential rotation of paired devices.

Global, since a token exchange presents only the credential and no user is in scope. Every
finder filters on an indexed hash column or the primary key.
"""

from datetime import datetime

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.devices import Device
from app.models.device_models import DeviceDocument, DeviceStatus, DeviceUpdate

_ACTIVE = Device.status == DeviceStatus.ACTIVE.value


class BridgeDevicesRepository(PostgresRepository[DeviceDocument, DeviceUpdate]):
    table = Device
    document_model = DeviceDocument
    update_model = DeviceUpdate
    uses_object_id = False

    async def rotate(
        self, current_hash: str, new_hash: str, *, at: datetime
    ) -> DeviceDocument | None:
        """Swap an active device's current hash for new_hash in one guarded UPDATE; None when none qualified.

        The row lock makes a concurrent rotation of the same hash wait for this one's commit
        and then match nothing.
        """
        return await self._update_one(
            DeviceUpdate(
                previous_refresh_token_hash=current_hash,
                refresh_token_hash=new_hash,
                last_seen_at=at,
            ),
            Device.refresh_token_hash == current_hash,
            _ACTIVE,
        )

    async def find_by_refresh_hash(self, token_hash: str) -> DeviceDocument | None:
        return await self._find_one(Device.refresh_token_hash == token_hash)

    async def find_by_previous_hash(self, token_hash: str) -> DeviceDocument | None:
        return await self._find_one(Device.previous_refresh_token_hash == token_hash)

    async def revoke(self, device_id: str, *, user_id: str) -> DeviceDocument | None:
        """Mark this user's device revoked, returning it; None when the user holds no such device."""
        return await self._apply_update(
            device_id, DeviceUpdate(status=DeviceStatus.REVOKED), Device.user_id == user_id
        )


bridge_device_repository = BridgeDevicesRepository()
