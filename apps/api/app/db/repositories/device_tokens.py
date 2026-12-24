"""Repository for the device_tokens table: Expo push tokens, one row per token.

User-scoped and addressed by the token itself, which is UNIQUE. A token follows its device, so
registering it again moves it to whoever is signed in there now.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import exists, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.identity import DeviceTokenRow, MobileDeviceRow
from app.db.unit_of_work import unit_of_work
from app.models.device_token_models import DeviceTokenDocument, DeviceTokenUpdate, PlatformType


class DeviceTokensRepository(UserScopedPostgresRepository[DeviceTokenDocument, DeviceTokenUpdate]):
    table = DeviceTokenRow
    document_model = DeviceTokenDocument
    update_model = DeviceTokenUpdate
    uses_object_id = True
    identity_field = "token"

    @unit_of_work
    async def register(
        self, *, user_id: str, token: str, platform: PlatformType, device_id: str
    ) -> bool:
        """Make token the phone's one push token, held by this user; True when the phone had none for them."""
        claim = {
            "user_id": user_id,
            "platform": platform.value,
            "device_id": device_id,
            "is_active": True,
        }
        held = await self._exists(
            DeviceTokenRow.user_id == user_id, DeviceTokenRow.device_id == device_id
        )
        # Apple and Google turn tokens over: the phone's last one would ring it a second time.
        await self._delete_where(
            DeviceTokenRow.device_id == device_id, DeviceTokenRow.token != token
        )
        await self._rowcount(
            pg_insert(DeviceTokenRow)
            .values(token=token, **claim)
            .on_conflict_do_update(index_elements=[DeviceTokenRow.token], set_=claim)
        )
        return not held

    async def count_other_phones(self, user_id: str, device_id: str) -> int:
        """How many phones the user has besides this one."""
        return await self._count(
            DeviceTokenRow.user_id == user_id, DeviceTokenRow.device_id.is_distinct_from(device_id)
        )

    async def list_active_tokens(
        self, user_id: str, *, platform: PlatformType | None = None
    ) -> list[str]:
        """Every active token this user holds (on one platform); reads the token column alone, as a push needs nothing else."""
        on_platform = [] if platform is None else [DeviceTokenRow.platform == platform.value]
        return await self._distinct(
            "token",
            DeviceTokenRow.user_id == user_id,
            DeviceTokenRow.is_active.is_(True),
            *on_platform,
        )

    async def has_active_since(self, user_id: str, since: datetime) -> bool:
        """Whether a phone linked to the user has an active token registered or renewed after since.

        The app before the rebuild registered phones it never linked: those take no news.
        """
        linked = exists().where(
            MobileDeviceRow.user_id == DeviceTokenRow.user_id,
            MobileDeviceRow.device_id == DeviceTokenRow.device_id,
        )
        return await self._exists(
            linked,
            DeviceTokenRow.user_id == user_id,
            DeviceTokenRow.is_active.is_(True),
            DeviceTokenRow.updated_at > since,
        )

    async def delete_for_device(self, user_id: str, device_id: str) -> bool:
        """Delete the token this user holds on one phone, so it gets nothing more for them; False when it had none."""
        return bool(
            await self._delete_where(
                DeviceTokenRow.user_id == user_id, DeviceTokenRow.device_id == device_id
            )
        )

    async def delete_for_user(self, user_id: str) -> int:
        """Delete every token this user holds, so nothing is pushed to any phone for them; return how many."""
        return await self._delete_where(DeviceTokenRow.user_id == user_id)

    async def deactivate(self, tokens: Sequence[str]) -> None:
        """Mark tokens inactive, whoever holds them, so list_active_tokens stops returning them."""
        await self._rowcount(
            sql_update(DeviceTokenRow)
            .where(DeviceTokenRow.token.in_(list(tokens)))
            .values(is_active=False)
        )


device_token_repository = DeviceTokensRepository()
