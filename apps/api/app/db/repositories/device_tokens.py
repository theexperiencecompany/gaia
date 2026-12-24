"""Repository for the device_tokens table: Expo push tokens, one row per token.

User-scoped and addressed by the token itself, which is UNIQUE. A token follows its device, so
registering it again moves it to whoever is signed in there now.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Boolean, ColumnClause, exists, literal_column, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.identity import DeviceTokenRow, MobileDeviceRow
from app.models.device_token_models import DeviceTokenDocument, DeviceTokenUpdate, PlatformType

#: True in RETURNING when the upsert inserted the row rather than updating an existing one.
_INSERTED: ColumnClause[bool] = literal_column("xmax = 0", Boolean)


class DeviceTokensRepository(UserScopedPostgresRepository[DeviceTokenDocument, DeviceTokenUpdate]):
    table = DeviceTokenRow
    document_model = DeviceTokenDocument
    update_model = DeviceTokenUpdate
    uses_object_id = True
    identity_field = "token"

    async def register(
        self, *, user_id: str, token: str, platform: PlatformType, device_id: str
    ) -> bool:
        """Put an active token on this user, taking it from any previous holder; True when it is new."""
        claim = {
            "user_id": user_id,
            "platform": platform.value,
            "device_id": device_id,
            "is_active": True,
        }
        statement = (
            pg_insert(DeviceTokenRow)
            .values(token=token, **claim)
            .on_conflict_do_update(index_elements=[DeviceTokenRow.token], set_=claim)
            .returning(_INSERTED)
        )
        inserted = await self._scalars(statement)
        return bool(inserted[0])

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

    async def delete_for_device(self, user_id: str, device_id: str) -> None:
        """Delete the tokens this user holds on one phone, so it gets nothing more for them."""
        await self._delete_where(
            DeviceTokenRow.user_id == user_id, DeviceTokenRow.device_id == device_id
        )

    async def deactivate(self, tokens: Sequence[str]) -> None:
        """Mark tokens inactive, whoever holds them, so list_active_tokens stops returning them."""
        await self._rowcount(
            sql_update(DeviceTokenRow)
            .where(DeviceTokenRow.token.in_(list(tokens)))
            .values(is_active=False)
        )


device_token_repository = DeviceTokensRepository()
