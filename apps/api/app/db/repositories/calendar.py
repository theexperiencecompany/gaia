"""Repository for the calendar table: per-user calendar preferences.

Global, one row per user (UNIQUE user_id). Stores the ids of the calendars a user has
selected to surface in the app.
"""

from datetime import UTC, datetime

from sqlalchemy import update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.productivity import CalendarPreferencesRow
from app.models.calendar_models import (
    CalendarPreferencesDocument,
    CalendarPreferencesUpdate,
)
from shared.py.ids import new_object_id


class CalendarRepository(
    PostgresRepository[CalendarPreferencesDocument, CalendarPreferencesUpdate]
):
    table = CalendarPreferencesRow
    document_model = CalendarPreferencesDocument
    update_model = CalendarPreferencesUpdate
    uses_object_id = True

    async def get_for_user(self, user_id: str) -> CalendarPreferencesDocument | None:
        return await self._find_one(CalendarPreferencesRow.user_id == user_id)

    async def set_selected_calendars(self, user_id: str, selected_calendars: list[str]) -> bool:
        """Upsert the user's selected-calendar ids; False when the stored selection is unchanged.

        One INSERT ... ON CONFLICT (user_id) DO UPDATE whose WHERE skips an identical selection,
        so no row comes back when nothing changed.
        """
        insert = pg_insert(CalendarPreferencesRow).values(
            id=new_object_id(),
            user_id=user_id,
            selected_calendars=selected_calendars,
            updated_at=datetime.now(UTC),
        )
        statement = insert.on_conflict_do_update(
            index_elements=[CalendarPreferencesRow.user_id],
            set_={
                "selected_calendars": insert.excluded.selected_calendars,
                "updated_at": insert.excluded.updated_at,
            },
            where=CalendarPreferencesRow.selected_calendars.is_distinct_from(
                insert.excluded.selected_calendars
            ),
        ).returning(CalendarPreferencesRow.id)
        return bool(await self._scalars(statement))

    async def repair_selected_calendars(
        self, user_id: str, loaded: list[str] | None, repaired: list[str]
    ) -> None:
        """Store the repaired selection only while the stored one is still what the read loaded.

        loaded None means the read found no preferences row, so only an absent row is written.
        """
        if loaded is None:
            await self._rowcount(
                pg_insert(CalendarPreferencesRow)
                .values(id=new_object_id(), user_id=user_id, selected_calendars=repaired)
                .on_conflict_do_nothing(index_elements=[CalendarPreferencesRow.user_id])
            )
            return
        await self._rowcount(
            sql_update(CalendarPreferencesRow)
            .where(
                CalendarPreferencesRow.user_id == user_id,
                CalendarPreferencesRow.selected_calendars == loaded,
            )
            .values(selected_calendars=repaired, updated_at=datetime.now(UTC))
        )


calendar_repository = CalendarRepository()
