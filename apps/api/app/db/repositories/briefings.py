"""Repository for the briefings table.

User-scoped: every operation is keyed by user_id plus a date and kind, or a brief id (the string
business key "brief_..."). One brief per (user_id, date, kind), UNIQUE. The delivery plan is
flattened into delivery_* columns, all NULL on a brief with no plan, and composed back into one
BriefDelivery on read; each delivery step and channel is appended in place.

No cache: the hot read (get_latest) is cheap, and list and range queries cannot be served by a
single-id entity cache.
"""

from datetime import UTC, datetime
from typing import ClassVar, TypeVar

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Text,
    and_,
    cast,
    column,
    func,
    literal,
    null,
    or_,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, aggregate_order_by
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import QueryableAttribute

from app.constants.briefing import BriefForm, BriefingKind
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.briefings import BriefingRow
from app.models.brief_document_models import (
    BriefCardRecord,
    BriefDelivery,
    BriefingModel,
    BriefingUpdate,
    DeliveryStep,
    new_briefing_id,
)


class _BriefingOwner(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str


class ExpiredBriefing(BaseModel):
    """A brief past its retention: whose it is, and the edition key its image is stored under."""

    id: str
    user_id: str
    edition_key: str | None = None


_DELIVERY = "delivery"
#: A text[] column, nullable (delivery_done) or not (delivered_channels).
_TextArray = TypeVar("_TextArray", list[str], list[str] | None)
_JSON_EMPTY_ARRAY = cast(literal("[]"), JSONB)
_TEXT_EMPTY_ARRAY = cast(literal("{}"), ARRAY(Text))
#: The delivery plan's members and the column each is stored in.
_DELIVERY_COLUMNS: dict[str, str] = {
    "push": "delivery_push",
    "channels": "delivery_channels",
    "notification_kind": "delivery_notification_kind",
    "held_ids": "delivery_held_ids",
    "draws": "delivery_draws",
    "shown": "delivery_shown",
    "done": "delivery_done",
    "completed_at": "delivery_completed_at",
}
_SETTLEMENT_COLUMNS: dict[str, str] = {
    "asked_goal": "delivery_settlement_asked_goal",
    "winds_down": "delivery_settlement_winds_down",
}
#: What a stored brief's rerun replaces; opened_at, delivered_channels and created_at survive it.
_RERUN_COLUMNS = (
    "payload",
    "link",
    "edition",
    *_DELIVERY_COLUMNS.values(),
    *_SETTLEMENT_COLUMNS.values(),
    "updated_at",
)
_ORDER_RECEIVED = [("date", DESCENDING), ("kind", DESCENDING)]
# A brief counts as delivered once every step of its delivery is done; one whose run died
# mid-delivery is finished by the next run, never regenerated or dropped.
_DELIVERED = BriefingRow.delivery_completed_at.is_not(None)
# A quiet day's note has no edition; a payload stored without a form is an edition.
_AN_EDITION = BriefingRow.payload["form"].astext.is_distinct_from(BriefForm.QUIET_NOTE.value)
_STAMP_CITY = BriefingRow.payload["stamp_city"].astext


def _delivery_values(delivery: BriefDelivery | None) -> dict[str, object]:
    """Return the delivery_* column values of a plan; all NULL when the brief has none."""
    if delivery is None:
        # A JSONB column's None must be SQL NULL, or the delivery_whole CHECK sees a JSON null.
        return {
            column_name: null()
            for column_name in (*_DELIVERY_COLUMNS.values(), *_SETTLEMENT_COLUMNS.values())
        }
    dumped = delivery.model_dump(mode="json")
    values: dict[str, object] = {
        column_name: dumped[member] for member, column_name in _DELIVERY_COLUMNS.items()
    }
    values["delivery_completed_at"] = delivery.completed_at
    values.update(
        {
            column_name: dumped["settlement"][member]
            for member, column_name in _SETTLEMENT_COLUMNS.items()
        }
    )
    return values


def _delivery_of(row: RowMapping) -> BriefDelivery | None:
    if row["delivery_push"] is None:
        return None
    plan: dict[str, object] = {
        member: row[column_name] for member, column_name in _DELIVERY_COLUMNS.items()
    }
    plan["settlement"] = {
        member: row[column_name] for member, column_name in _SETTLEMENT_COLUMNS.items()
    }
    return BriefDelivery.model_validate(plan)


def _appended(
    array: QueryableAttribute[_TextArray], values: list[str]
) -> ColumnElement[_TextArray]:
    """Return array with each of values it lacks appended in order, as $addToSet $each did."""
    fresh = (
        func.unnest(cast(list(dict.fromkeys(values)), ARRAY(Text)))
        .table_valued(column("value", Text), with_ordinality="position")
        .render_derived("fresh")
    )
    missing = (
        select(
            func.coalesce(
                func.array_agg(aggregate_order_by(fresh.c.value, fresh.c.position)),
                _TEXT_EMPTY_ARRAY,
            )
        )
        .where(func.coalesce(~array.any(fresh.c.value), True))
        .scalar_subquery()
    )
    return func.array_cat(array, missing)


def _card_payload() -> ColumnElement[object]:
    """Return the payload fields a card reads, built in SQL so a card never loads the whole payload."""
    section = (
        func.jsonb_array_elements(BriefingRow.payload["sections"])
        .table_valued(column("value", JSONB), with_ordinality="position")
        .render_derived("section")
    )
    item = (
        func.jsonb_array_elements(section.c.value["items"])
        .table_valued(column("value", JSONB), with_ordinality="position")
        .render_derived("item")
    )
    item_kinds = select(
        func.coalesce(
            func.jsonb_agg(
                aggregate_order_by(
                    func.jsonb_strip_nulls(func.jsonb_build_object("kind", item.c.value["kind"])),
                    item.c.position,
                )
            ),
            _JSON_EMPTY_ARRAY,
        )
    ).scalar_subquery()
    sections = select(
        func.coalesce(
            func.jsonb_agg(
                aggregate_order_by(func.jsonb_build_object("items", item_kinds), section.c.position)
            ),
            _JSON_EMPTY_ARRAY,
        )
    ).scalar_subquery()
    return func.jsonb_build_object(
        "headline",
        BriefingRow.payload["headline"],
        "template_family",
        BriefingRow.payload["template_family"],
        "stamp_city",
        BriefingRow.payload["stamp_city"],
        "sections",
        sections,
        type_=JSONB,
    ).label("payload")


_CARD_COLUMNS = (
    BriefingRow.id,
    BriefingRow.date,
    BriefingRow.kind,
    BriefingRow.edition,
    _card_payload(),
)


class BriefingsRepository(UserScopedPostgresRepository[BriefingModel, BriefingUpdate]):
    table = BriefingRow
    document_model = BriefingModel
    update_model = BriefingUpdate
    uses_object_id = False
    composed_fields: ClassVar[frozenset[str]] = frozenset({_DELIVERY})

    # ------------------------------------------------- row <-> document mapping

    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(
                self._column(name)
                for name in (*_DELIVERY_COLUMNS.values(), *_SETTLEMENT_COLUMNS.values())
            ),
        ]

    def _to_model(self, row: RowMapping) -> BriefingModel:
        fields: dict[str, object] = {
            name: row[name]
            for name in BriefingModel.model_fields
            if name not in self.composed_fields
        }
        fields[_DELIVERY] = _delivery_of(row)
        return BriefingModel.model_validate(fields)

    def _row_values(self, doc: BriefingModel) -> dict[str, object]:
        return {**self._dump(doc), **_delivery_values(doc.delivery)}

    async def _cards(self, *where: ColumnElement[bool], limit: int = 0) -> list[BriefCardRecord]:
        statement = select(*_CARD_COLUMNS).where(*where).order_by(*self._order_by(_ORDER_RECEIVED))
        if limit:
            statement = statement.limit(limit)
        return [BriefCardRecord.model_validate(dict(row)) for row in await self._rows(statement)]

    # ------------------------------------------------------------------ reads

    async def get_before_date(
        self, user_id: str, *, kind: BriefingKind | None, before_date: str
    ) -> BriefingModel | None:
        """Return the latest briefing of kind, or of any kind when None, strictly before before_date.

        before_date is YYYY-MM-DD, compared lexically; a daily and a digest on one date go
        newest made first.
        """
        of_kind = () if kind is None else (BriefingRow.kind == kind,)
        return await self._find_one(
            self._owned_by(user_id),
            BriefingRow.date < before_date,
            *of_kind,
            sort=[("date", DESCENDING), ("created_at", DESCENDING)],
        )

    async def list_recent(
        self,
        user_id: str,
        *,
        limit: int,
        kind: BriefingKind | None = None,
        editions_only: bool = False,
    ) -> list[BriefingModel]:
        """Return the delivered briefings newest brief date first, a weekly ahead of the daily on its day.

        Only a delivered brief is one the user received; a stored one that never went out is
        regenerated by its retry. Ordered by date, not write time: a backfilled brief is written
        after newer days. kind=None reads every kind; the winback lookback passes kind=daily so
        a weekly digest never breaks a daily unacknowledged-streak count.
        """
        where = [self._owned_by(user_id), _DELIVERED]
        if kind is not None:
            where.append(BriefingRow.kind == kind)
        if editions_only:
            where.append(_AN_EDITION)
        return await self._find(*where, sort=_ORDER_RECEIVED, limit=limit)

    async def get_card(self, briefing_id: str, user_id: str) -> BriefCardRecord | None:
        """Return the user's brief read for its card alone, or None when they have no such brief."""
        cards = await self._cards(BriefingRow.id == briefing_id, self._owned_by(user_id))
        return cards[0] if cards else None

    async def list_cards(
        self, user_id: str, *, limit: int, before: BriefCardRecord | None = None
    ) -> list[BriefCardRecord]:
        """Return the user's editions as their cards, ordered as list_recent orders them.

        A quiet note has no edition, so it is never listed. before starts the list right
        after that brief, the archive's next page.
        """
        where = [self._owned_by(user_id), _AN_EDITION]
        if before is not None:
            # (date, kind) is unique per user, so this resumes the sort exactly after it
            where.append(
                or_(
                    BriefingRow.date < before.date,
                    and_(BriefingRow.date == before.date, BriefingRow.kind < before.kind),
                )
            )
        return await self._cards(*where, limit=limit)

    async def list_stamped(self, user_id: str) -> list[BriefCardRecord]:
        """Return each Air Mail city's first delivered brief as its card's fields, oldest first.

        A city counts once, on the day its stamp first arrived.
        """
        firsts = (
            select(*_CARD_COLUMNS)
            .distinct(_STAMP_CITY)
            .where(self._owned_by(user_id), _STAMP_CITY.is_not(None), _DELIVERED)
            .order_by(_STAMP_CITY, BriefingRow.date, BriefingRow.created_at)
            .subquery()
        )
        statement = select(firsts).order_by(firsts.c.date)
        return [BriefCardRecord.model_validate(dict(row)) for row in await self._rows(statement)]

    async def owner_of_edition(self, key: str) -> str | None:
        """Return who owns the brief an edition key belongs to, for a caller holding its signed URL."""
        owners = await self._scalars(
            select(BriefingRow.user_id).where(BriefingRow.edition["key"].astext == key)
        )
        return str(owners[0]) if owners else None

    async def edition_keys_of(self, user_id: str) -> list[str]:
        """Return the key of every edition image the user's briefs are stored with."""
        key = BriefingRow.edition["key"].astext
        keys = await self._scalars(
            select(key).where(self._owned_by(user_id), key.is_not(None)).distinct()
        )
        return [str(found) for found in keys]

    async def list_expired(self, created_before: datetime, limit: int) -> list[ExpiredBriefing]:
        """Return up to limit briefs written before created_before, oldest first, for the retention sweep."""
        statement = (
            select(
                BriefingRow.id,
                BriefingRow.user_id,
                BriefingRow.edition["key"].astext.label("edition_key"),
            )
            .where(BriefingRow.created_at < created_before)
            .order_by(BriefingRow.created_at)
            .limit(limit)
        )
        return [ExpiredBriefing.model_validate(dict(row)) for row in await self._rows(statement)]

    async def has_daily_briefing(self, user_id: str) -> bool:
        """Whether the user has ever received a daily briefing (first-briefing gate)."""
        return await self._exists(self._owned_by(user_id), BriefingRow.kind == BriefingKind.DAILY)

    async def was_delivered(self, user_id: str, date: str, kind: BriefingKind) -> bool:
        """Whether the (user, date, kind) brief's delivery completed.

        A brief whose delivery never completed does not count, so a retry can still finish it.
        """
        return await self._exists(*self._brief_of(user_id, date, kind), _DELIVERED)

    def _brief_of(
        self, user_id: str, date: str, kind: BriefingKind
    ) -> tuple[ColumnElement[bool], ...]:
        return (self._owned_by(user_id), BriefingRow.date == date, BriefingRow.kind == kind)

    async def find_for_date(
        self, user_id: str, date: str, kind: BriefingKind
    ) -> BriefingModel | None:
        """Return the (user, date, kind) brief, delivered or not."""
        return await self._find_one(*self._brief_of(user_id, date, kind))

    async def briefing_id_for(self, user_id: str, date: str, kind: BriefingKind) -> str:
        """Return the id the (user, date, kind) brief has, or the fresh one it will be stored under."""
        existing = await self.find_for_date(user_id, date, kind)
        return existing.id if existing else new_briefing_id()

    # ----------------------------------------------------------------- writes

    async def upsert_briefing(self, brief: BriefingModel) -> BriefingModel:
        """Store the brief's payload, link, edition and delivery plan (one per user/date/kind) under its id.

        A rerun keeps opened_at, delivered_channels and created_at. Stored before delivery, so
        the dashboard never misses a brief that reached a channel. A racing run's brief stored
        first under another id, or another brief holding this id, raises AlreadyExistsError.
        """
        minted = brief.model_copy(
            update={"created_at": datetime.now(UTC), "delivered_channels": [], "opened_at": None}
        )
        insert = self._insert_statement(minted)
        statement = insert.on_conflict_do_update(
            index_elements=[BriefingRow.id],
            set_={name: insert.excluded[name] for name in _RERUN_COLUMNS},
            where=and_(
                BriefingRow.user_id == insert.excluded.user_id,
                BriefingRow.date == insert.excluded.date,
                BriefingRow.kind == insert.excluded.kind,
            ),
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise AlreadyExistsError(f"briefing id {brief.id} belongs to another brief")
        return stored

    async def record_step(
        self, user_id: str, briefing_id: str, step: DeliveryStep, reached: list[str]
    ) -> None:
        """Record one delivery step done, and the channels it reached the user on."""
        await self._rowcount(
            sql_update(BriefingRow)
            .where(BriefingRow.id == briefing_id, self._owned_by(user_id))
            .values(
                delivery_done=_appended(BriefingRow.delivery_done, [step.value]),
                delivered_channels=_appended(BriefingRow.delivered_channels, reached),
                updated_at=datetime.now(UTC),
            )
        )

    async def complete_delivery(self, user_id: str, briefing_id: str) -> None:
        """Mark the brief's delivery complete: every step is done and its held results consumed."""
        now = datetime.now(UTC)
        await self._rowcount(
            sql_update(BriefingRow)
            .where(BriefingRow.id == briefing_id, self._owned_by(user_id))
            .values(delivery_completed_at=now, updated_at=now)
        )

    async def mark_opened(self, user_id: str, briefing_id: str) -> BriefingModel | None:
        """Stamp opened_at once (idempotent).

        Return None when already opened or the briefing does not exist.
        """
        return await self._apply_update(
            briefing_id,
            BriefingUpdate(opened_at=datetime.now(UTC)),
            self._owned_by(user_id),
            BriefingRow.opened_at.is_(None),
        )


briefing_repository = BriefingsRepository()
