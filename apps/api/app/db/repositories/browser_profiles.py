"""Provide the repository for the browser_profiles table, one saved login per user and domain.

Uncached: a profile is read once per browser task, right before the session is created, and
written once when a task ends with a fresh storage_state. Rows expire 90 days after their last
write (app/db/retention.py).
"""

from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.browser_sandbox import BrowserProfileRow
from app.models.browser_models import (
    BrowserLoginProvenance,
    BrowserProfileDocument,
    BrowserProfileUpdate,
)
from shared.py.ids import new_object_id


class BrowserProfilesRepository(
    UserScopedPostgresRepository[BrowserProfileDocument, BrowserProfileUpdate]
):
    """Persistence for per-domain browser login profiles."""

    table = BrowserProfileRow
    document_model = BrowserProfileDocument
    update_model = BrowserProfileUpdate
    uses_object_id = True

    async def get_for_domain(self, user_id: str, domain: str) -> BrowserProfileDocument | None:
        """Return the saved profile for a domain, or None."""
        return await self._find_one(
            BrowserProfileRow.user_id == user_id, BrowserProfileRow.domain == domain
        )

    async def upsert_storage_state_blob(
        self,
        user_id: str,
        domain: str,
        storage_state_blob: str,
        provenance: BrowserLoginProvenance | None = None,
    ) -> None:
        """Set the user's encrypted storage_state for domain, creating the row on first use.

        provenance is written only on the CLI import path; the generic task-end save passes
        None and leaves any existing provenance intact.
        """
        now = datetime.now(UTC)
        written: dict[str, object] = {"storage_state_blob": storage_state_blob, "updated_at": now}
        if provenance is not None:
            written.update(provenance.model_dump())
        statement = pg_insert(BrowserProfileRow).values(
            id=new_object_id(), user_id=user_id, domain=domain, created_at=now, **written
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[BrowserProfileRow.user_id, BrowserProfileRow.domain], set_=written
            )
        )

    async def delete_for_user(self, user_id: str, domain: str | None = None) -> int:
        """Delete saved logins for user_id, optionally scoped to one domain; returns the count."""
        where = [BrowserProfileRow.user_id == user_id]
        if domain is not None:
            where.append(BrowserProfileRow.domain == domain)
        return await self._delete_where(*where)


browser_profile_repository = BrowserProfilesRepository()
