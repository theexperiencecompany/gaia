"""Repository for the briefing_state table and its briefing_state_shuffle_bags rows: one row per user.

Addressed by user_id (UNIQUE). Every write but clear_wind_down is an upsert, so a user's row
appears with the first thing stored for them and a missing row reads as every default. The
idle ladder is four wind_down_* columns, composed back into one wind_down; each shuffle bag is a
child row, read in the same statement as a JSON object keyed by bag. No cache: briefs and the
briefing settings read it a few times a day, never per request.
"""

from datetime import UTC, date, datetime
from typing import ClassVar, override

from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Text,
    func,
    literal_column,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.briefing import BriefingBag
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.briefings import BriefingShuffleBagRow, BriefingStateRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.briefing_state_models import (
    BriefingStateDocument,
    BriefingStateUpdate,
    BriefingWindDown,
    DayZeroHello,
    ShuffleBag,
)

_WIND_DOWN = "wind_down"
_SHUFFLE_BAGS = "shuffle_bags"
_SCHEDULE = "schedule"
_Bag = BriefingShuffleBagRow
#: The wind_down member each column holds.
_WIND_DOWN_COLUMNS: dict[str, str] = {
    "wind_down_idle_days": "idle_days",
    "wind_down_date": "date",
    "wind_down_wound_down_since": "wound_down_since",
    "wind_down_goal_asked_at": "goal_asked_at",
}
#: What waking the loop clears; when a goal was last asked about survives it.
_IDLE_STREAK = ("wind_down_idle_days", "wind_down_date", "wind_down_wound_down_since")
#: The enclosing statement's briefing_state.id, named outright: a child subquery in an INSERT's
#: or UPDATE's RETURNING list is not auto-correlated.
_OUTER_USER_ID: ColumnClause[str] = literal_column(
    f"{BriefingStateRow.__tablename__}.user_id", Text
)


def _shuffle_bags_subquery() -> ColumnElement[object]:
    bag = func.jsonb_build_object("order", _Bag.member_order, "index", _Bag.next_index)
    return typed_sql(
        select(func.jsonb_object_agg(_Bag.bag, bag))
        .where(_Bag.user_id == _OUTER_USER_ID)
        .scalar_subquery()
        .label(_SHUFFLE_BAGS)
    )


def _wind_down_of(row: RowMapping) -> BriefingWindDown | None:
    """Compose the idle ladder from its columns: None when none is set, idle_days 0 when unset."""
    members = {
        member: row[column]
        for column, member in _WIND_DOWN_COLUMNS.items()
        if row[column] is not None
    }
    return BriefingWindDown.model_validate(members) if members else None


class BriefingStateRepository(PostgresRepository[BriefingStateDocument, BriefingStateUpdate]):
    table = BriefingStateRow
    document_model = BriefingStateDocument
    update_model = BriefingStateUpdate
    uses_object_id = True
    identity_field = "user_id"
    composed_fields: ClassVar[frozenset[str]] = frozenset({_WIND_DOWN, _SHUFFLE_BAGS})

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(name) for name in _WIND_DOWN_COLUMNS),
            _shuffle_bags_subquery(),
        ]

    @override
    def _to_model(self, row: RowMapping) -> BriefingStateDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in BriefingStateDocument.model_fields
            if name not in self.composed_fields
        }
        if fields[_SCHEDULE] is None:
            del fields[_SCHEDULE]
        fields[_WIND_DOWN] = _wind_down_of(row)
        fields[_SHUFFLE_BAGS] = row[_SHUFFLE_BAGS] or {}
        return BriefingStateDocument.model_validate(fields)

    async def state_for(self, user_id: str) -> BriefingStateDocument:
        """Return the user's briefing state; a user nothing was stored for has every default."""
        return await self.get(user_id) or BriefingStateDocument(user_id=user_id)

    async def _set(self, user_id: str, values: dict[str, object]) -> None:
        """Set values on the user's row, creating it when absent; no values only touches the row."""
        row = {"user_id": user_id, **values}
        await self._rowcount(
            pg_insert(BriefingStateRow)
            .values(row)
            .on_conflict_do_update(index_elements=[BriefingStateRow.user_id], set_=row)
        )

    @unit_of_work
    async def set_bag(self, user_id: str, bag: BriefingBag, state: ShuffleBag) -> None:
        """Persist one shuffle bag's advanced state (see shuffle_bag.draw)."""
        values = {
            "member_order": state.order,
            "next_index": state.index,
        }
        await self._set(user_id, {})
        await self._rowcount(
            pg_insert(_Bag)
            .values(user_id=user_id, bag=bag, **values)
            .on_conflict_do_update(index_elements=[_Bag.user_id, _Bag.bag], set_=values)
        )

    async def set_idle_day(self, user_id: str, *, idle_days: int, day: date) -> None:
        """Persist today's idle/active outcome on the idle ladder."""
        await self._set(user_id, {"wind_down_idle_days": idle_days, "wind_down_date": day})

    async def enter_wind_down(self, user_id: str) -> None:
        """Stamp now as when the brief loop wound down."""
        # pragma: no mutate start — a naive local time reads as the same instant
        await self._set(user_id, {"wind_down_wound_down_since": datetime.now(UTC)})
        # pragma: no mutate end

    async def record_goal_question(self, user_id: str) -> None:
        """Stamp now as when a brief last asked whether the user's goal is still live."""
        # pragma: no mutate start — a naive local time reads as the same instant
        await self._set(user_id, {"wind_down_goal_asked_at": datetime.now(UTC)})
        # pragma: no mutate end

    async def clear_wind_down(self, user_id: str) -> None:
        """Wake the loop: clear the idle streak and the wind-down, keeping when a goal was last asked about."""
        await self._rowcount(
            sql_update(BriefingStateRow)
            .where(BriefingStateRow.user_id == user_id)
            .values(dict.fromkeys(_IDLE_STREAK))
        )

    async def mark_day_zero_hello_sent(self, user_id: str, platform: str) -> None:
        """Record that GAIA's first text after a platform link went out, and where."""
        hello = DayZeroHello(platform=platform)
        # pragma: no mutate start — DayZeroHello holds one str, which dumps the same in either mode
        await self._set(user_id, {"day_zero_hello": hello.model_dump(mode="json")})
        # pragma: no mutate end


briefing_state_repository = BriefingStateRepository()
