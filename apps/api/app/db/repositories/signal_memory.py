"""Repository for signal_memory: what the brief remembers about each item it has seen.

One row per (user_id, integration_id, external_id) (UNIQUE); a memory not seen for 90 days
expires (app/db/retention.py).
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import ColumnElement, and_, case, or_, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import ASCENDING, UserScopedPostgresRepository
from app.db.tables.briefings import SignalMemoryRow
from app.models.scout_models import (
    Sighted,
    Signal,
    SignalMemoryDocument,
    SignalMemoryUpdate,
    assignees_of,
)
from shared.py.ids import new_object_id


def _one_of(signals: Sequence[Sighted]) -> ColumnElement[bool]:
    external_ids: dict[str | None, list[str]] = {}
    for signal in signals:
        external_ids.setdefault(signal.integration_id, []).append(signal.external_id)
    return or_(
        *(
            and_(
                SignalMemoryRow.integration_id.is_not_distinct_from(integration_id),
                SignalMemoryRow.external_id.in_(ids),
            )
            for integration_id, ids in external_ids.items()
        )
    )


class SignalMemoryRepository(
    UserScopedPostgresRepository[SignalMemoryDocument, SignalMemoryUpdate]
):
    table = SignalMemoryRow
    document_model = SignalMemoryDocument
    update_model = SignalMemoryUpdate
    uses_object_id = True

    async def find_for(
        self, user_id: str, signals: Sequence[Sighted]
    ) -> list[SignalMemoryDocument]:
        """Return what the user's memory holds for any of signals."""
        if not signals:
            return []
        return await self._find(SignalMemoryRow.user_id == user_id, _one_of(signals))

    async def record_seen(self, user_id: str, signals: Sequence[Sighted], at: datetime) -> None:
        """Remember each signal's state as of at, in one statement; a first sighting stamps first_seen.

        A signal listed twice keeps its last state: one upsert may not touch a row twice.
        """
        if not signals:
            return
        latest = {(s.integration_id, s.external_id): s.state for s in signals}
        statement = pg_insert(SignalMemoryRow).values(
            [
                {
                    "id": new_object_id(),
                    "user_id": user_id,
                    "integration_id": integration_id,
                    "external_id": external_id,
                    "first_seen": at,
                    "last_seen": at,
                    "last_state": state,
                }
                for (integration_id, external_id), state in latest.items()
            ]
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[
                    SignalMemoryRow.user_id,
                    SignalMemoryRow.integration_id,
                    SignalMemoryRow.external_id,
                ],
                set_={
                    "last_state": statement.excluded.last_state,
                    "last_seen": statement.excluded.last_seen,
                },
            )
        )

    async def record_signals(self, user_id: str, signals: Sequence[Signal], at: datetime) -> None:
        """Remember each scout row as of at: its state, due date, title, assignees and amount.

        changed_at moves to at when any of them differs from what memory held; a row seen again
        is no longer gone. A row listed twice keeps its last sighting.
        """
        if not signals:
            return
        latest = {(s.integration_id, s.external_id): s for s in signals}
        statement = pg_insert(SignalMemoryRow).values(
            [
                {
                    "id": new_object_id(),
                    "user_id": user_id,
                    "integration_id": integration_id,
                    "external_id": external_id,
                    "first_seen": at,
                    "last_seen": at,
                    "last_state": signal.state,
                    "last_due_at": signal.due_at,
                    "last_title": signal.title,
                    "last_assignees": assignees_of(signal),
                    "last_amount": signal.amount,
                }
                for (integration_id, external_id), signal in latest.items()
            ]
        )
        new = statement.excluded
        tracked = ("last_state", "last_due_at", "last_title", "last_assignees", "last_amount")
        moved = or_(
            *(getattr(SignalMemoryRow, c).is_distinct_from(getattr(new, c)) for c in tracked)
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[
                    SignalMemoryRow.user_id,
                    SignalMemoryRow.integration_id,
                    SignalMemoryRow.external_id,
                ],
                set_={
                    **{c: getattr(new, c) for c in tracked},
                    "last_seen": new.last_seen,
                    "changed_at": case((moved, new.last_seen), else_=SignalMemoryRow.changed_at),
                    "gone_at": None,
                    "gone_state": None,
                },
            )
        )

    async def mark_gone(
        self, user_id: str, integration_id: str, read_at: datetime, at: datetime, *, since: datetime
    ) -> int:
        """Mark gone each row a complete read at read_at did not return; returns the count.

        Only rows seen since its watch was learned can go: a row an earlier, wider watch read is unknown to it.
        """
        return await self._rowcount(
            sql_update(SignalMemoryRow)
            .where(
                SignalMemoryRow.user_id == user_id,
                SignalMemoryRow.integration_id == integration_id,
                SignalMemoryRow.last_seen >= since,
                SignalMemoryRow.last_seen < read_at,
                SignalMemoryRow.gone_at.is_(None),
            )
            .values(gone_at=at, gone_state=SignalMemoryRow.last_state)
        )

    async def find_gone_since(self, user_id: str, since: datetime) -> list[SignalMemoryDocument]:
        """Return the user's scout rows that went at or after since, oldest going first."""
        return await self._find(
            SignalMemoryRow.user_id == user_id,
            SignalMemoryRow.gone_at >= since,
            sort=[("gone_at", ASCENDING)],
        )

    async def mark_shown(self, user_id: str, signals: Sequence[Sighted], at: datetime) -> None:
        """Count one more showing of each remembered signal, at at."""
        if not signals:
            return
        await self._rowcount(
            sql_update(SignalMemoryRow)
            .where(SignalMemoryRow.user_id == user_id, _one_of(signals))
            .values(times_shown=SignalMemoryRow.times_shown + 1, last_shown=at)
        )

    async def delete_for_integration(self, user_id: str, integration_id: str) -> int:
        """Forget everything the user's scouts saw through one integration; returns the count."""
        return await self._delete_where(
            SignalMemoryRow.user_id == user_id, SignalMemoryRow.integration_id == integration_id
        )


signal_memory_repository = SignalMemoryRepository()
