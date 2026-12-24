"""Repository for the pending_platform_registrations table.

Global, one row per handle a user registered upstream and has not linked, or could not give
back. The UNIQUE (platform, platform_user_id) keeps two accounts from claiming the same handle;
created_at anchors the sweep that releases abandoned registrations.
"""

from datetime import datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.platform_links import Platform
from app.db.repositories.postgres_base import ASCENDING, PostgresRepository
from app.db.tables.identity import PendingPlatformRegistrationRow
from app.models.platform_models import (
    PendingPlatformRegistrationDocument,
    PendingPlatformRegistrationUpdate,
)

_Row = PendingPlatformRegistrationRow


class PendingPlatformRegistrationsRepository(
    PostgresRepository[PendingPlatformRegistrationDocument, PendingPlatformRegistrationUpdate]
):
    table = PendingPlatformRegistrationRow
    document_model = PendingPlatformRegistrationDocument
    update_model = PendingPlatformRegistrationUpdate
    uses_object_id = True

    async def record(
        self, *, user_id: str, platform: Platform, platform_user_id: str, created_at: datetime
    ) -> PendingPlatformRegistrationDocument | None:
        """Record the user's pending registration of this handle, restarting its expiry clock.

        Returns None when the handle is already pending on a different account, leaving that
        account's registration as it was. Handles this user registered earlier stay recorded.
        """
        document = PendingPlatformRegistrationDocument(
            user_id=user_id,
            platform=platform,
            platform_user_id=platform_user_id,
            created_at=created_at,
        )
        inserted = pg_insert(_Row).values(self._insert_values(document))
        claim = inserted.on_conflict_do_update(
            index_elements=[_Row.platform, _Row.platform_user_id],
            set_={"created_at": inserted.excluded.created_at},
            where=_Row.user_id == inserted.excluded.user_id,
        ).returning(*self._document_columns())
        return await self._one(claim)

    async def list_for_user(
        self, user_id: str, platform: str
    ) -> list[PendingPlatformRegistrationDocument]:
        return await self._find(
            _Row.user_id == user_id, _Row.platform == platform, sort=[("created_at", ASCENDING)]
        )

    async def find_older_than(
        self, platform: str, cutoff: datetime
    ) -> list[PendingPlatformRegistrationDocument]:
        return await self._find(
            _Row.platform == platform, _Row.created_at < cutoff, sort=[("created_at", ASCENDING)]
        )

    async def delete_for_user(self, user_id: str, platform: str) -> int:
        return await self._delete_where(_Row.user_id == user_id, _Row.platform == platform)

    async def delete_by_platform_user_id(self, platform: str, platform_user_id: str) -> int:
        return await self._delete_where(
            _Row.platform == platform, _Row.platform_user_id == platform_user_id
        )


pending_platform_registration_repository = PendingPlatformRegistrationsRepository()
