"""Repository for the put_off_asks table: what the user wants to be asked again later."""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.tasks import PutOffAskRow
from app.models.task_ask_models import PutOffAsk, PutOffAskUpdate


class PutOffAskRepository(UserScopedPostgresRepository[PutOffAsk, PutOffAskUpdate]):
    table = PutOffAskRow
    document_model = PutOffAsk
    update_model = PutOffAskUpdate
    uses_object_id = False
    identity_field = "task_id"

    async def put_off(self, ask: PutOffAsk) -> None:
        """Leave out what a task asks until its time, in place of what was put off on it before."""
        row = pg_insert(PutOffAskRow).values(self._insert_values(ask))
        await self._execute(
            row.on_conflict_do_update(
                index_elements=[PutOffAskRow.task_id],
                set_={"asked": row.excluded.asked, "until": row.excluded.until},
            )
        )

    async def of_user(self, user_id: str, now: datetime) -> dict[str, PutOffAsk]:
        """Return what the user is not to be asked yet, by task."""
        found = await self._find(PutOffAskRow.user_id == user_id, PutOffAskRow.until > now)
        return {ask.task_id: ask for ask in found}

    async def due(self, now: datetime, *, limit: int) -> Sequence[PutOffAsk]:
        """Return what is to be asked again by now, the longest due first."""
        return await self._find(PutOffAskRow.until <= now, sort=[("until", 1)], limit=limit)

    async def is_over(self, ask: PutOffAsk) -> bool:
        """End what was put off now that its time came; False when it was put off again or ended meanwhile."""
        gone = await self._delete_where(
            PutOffAskRow.task_id == ask.task_id,
            PutOffAskRow.user_id == ask.user_id,
            PutOffAskRow.until == ask.until,
        )
        return gone > 0


put_off_ask_repository = PutOffAskRepository()
