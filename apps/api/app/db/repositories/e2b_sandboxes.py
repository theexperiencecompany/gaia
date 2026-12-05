"""Repository for the e2b_sandboxes table: one sandbox row per user (UNIQUE user_id).

Global, keyed by user_id. record_acquisition is one upsert that stamps the live sandbox and
increments the invocation counter; the state transitions (pause, dead, touch) are single UPDATEs.
"""

from datetime import UTC, datetime

from sqlalchemy import ColumnElement, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.browser_sandbox import E2bSandboxRow
from app.models.sandbox_models import (
    E2bSandboxDocument,
    E2bSandboxState,
    E2bSandboxUpdate,
    SandboxAcquisition,
)
from shared.py.ids import new_object_id

_NOT_DEAD = E2bSandboxRow.state != E2bSandboxState.DEAD.value


class E2bSandboxesRepository(PostgresRepository[E2bSandboxDocument, E2bSandboxUpdate]):
    table = E2bSandboxRow
    document_model = E2bSandboxDocument
    update_model = E2bSandboxUpdate
    uses_object_id = True

    async def get_for_user(self, user_id: str) -> E2bSandboxDocument | None:
        """Return the user's sandbox row, or None before their first acquire."""
        return await self._find_one(E2bSandboxRow.user_id == user_id)

    async def _set(self, values: dict[str, object], *where: ColumnElement[bool]) -> None:
        await self._rowcount(
            sql_update(E2bSandboxRow).where(*where).values(**values, updated_at=datetime.now(UTC))
        )

    async def record_acquisition(self, acquisition: SandboxAcquisition) -> None:
        """Upsert the user's active sandbox and bump total_invocations.

        created_at is set only on insert; every acquire refreshes the rest.
        """
        live: dict[str, object] = {
            "sandbox_id": acquisition.sandbox_id,
            "template_id": acquisition.template_id,
            "shard_id": acquisition.shard_id,
            "state": E2bSandboxState.ACTIVE.value,
            "workspace_version": acquisition.workspace_version,
            "last_used_at": acquisition.timestamp,
            "last_canary_ts": acquisition.last_canary_ts,
            "updated_at": datetime.now(UTC),
        }
        statement = pg_insert(E2bSandboxRow).values(
            id=new_object_id(),
            user_id=acquisition.user_id,
            created_at=acquisition.timestamp,
            total_invocations=1,
            **live,
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[E2bSandboxRow.user_id],
                set_={**live, "total_invocations": E2bSandboxRow.total_invocations + 1},
            )
        )

    async def mark_paused(self, user_id: str, *, timestamp: datetime) -> None:
        """Record that the user's sandbox was paused at timestamp."""
        await self._set(
            {"state": E2bSandboxState.PAUSED.value, "paused_at": timestamp},
            E2bSandboxRow.user_id == user_id,
        )

    async def mark_dead(self, user_id: str, *, sandbox_id: str | None, timestamp: datetime) -> None:
        """Mark the user's sandbox dead; given a sandbox_id, only while the row still names it."""
        where = [E2bSandboxRow.user_id == user_id]
        if sandbox_id is not None:
            where.append(E2bSandboxRow.sandbox_id == sandbox_id)
        await self._set({"state": E2bSandboxState.DEAD.value, "last_used_at": timestamp}, *where)

    async def touch_last_used(self, user_id: str, *, timestamp: datetime) -> None:
        """Record that the user's sandbox was used at timestamp."""
        await self._set({"last_used_at": timestamp}, E2bSandboxRow.user_id == user_id)

    async def find_idle_user_ids(self, *, cutoff: datetime) -> list[str]:
        """User ids whose sandbox is idle past cutoff and not already dead."""
        return await self._distinct("user_id", E2bSandboxRow.last_used_at < cutoff, _NOT_DEAD)

    async def find_live_user_ids_on_template(self, template_id: str) -> list[str]:
        """User ids with a non-dead sandbox built from template_id (the keep-warm candidates)."""
        return await self._distinct("user_id", _NOT_DEAD, E2bSandboxRow.template_id == template_id)

    async def sandbox_ids_for_user(self, user_id: str) -> list[str]:
        """Return the E2B sandbox ids recorded for one user, for account erasure to kill."""
        return await self._distinct(
            "sandbox_id", E2bSandboxRow.user_id == user_id, E2bSandboxRow.sandbox_id.is_not(None)
        )


e2b_sandbox_repository = E2bSandboxesRepository()
