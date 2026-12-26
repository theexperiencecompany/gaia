"""Repository for broadcasts and their recipients.

Everyone is written down as waiting in the statement that starts the broadcast. A run locks the
broadcast's row, so two runs never take the same people and a pause waits for the run in progress;
it settles each person in the transaction that owes their email, so a crash undoes both.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Select, exists, func, literal, select, true, update as sql_update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.broadcasts import BroadcastStatus, RecipientStatus
from app.constants.email import EmailTopic
from app.db.repositories.audiences import in_audience
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.broadcasts import BroadcastRecipientRow, BroadcastRow
from app.db.tables.identity import UserRow
from app.db.unit_of_work import unit_of_work
from app.db.user_predicates import last_seen, takes_topic
from app.models.broadcast_models import (
    AudienceRule,
    BroadcastDetail,
    BroadcastDocument,
    BroadcastSummary,
    BroadcastUpdate,
    NextPerson,
)

_Row, _Recipient = BroadcastRow, BroadcastRecipientRow
_LISTED = 200


def _counted(view: type[BroadcastSummary]) -> Select[tuple[object, ...]]:
    """Select a view's columns of every broadcast, with how many people have each status."""
    copies = (
        select(
            *(
                func.count().filter(_Recipient.status == status.value).label(status.value)
                for status in RecipientStatus
            )
        )
        .where(_Recipient.broadcast_id == _Row.id)
        .lateral()
    )
    columns = [column for column in _Row.__table__.c if column.name in view.model_fields]
    return select(*columns, *copies.c).join(copies, true())


class BroadcastRepository(PostgresRepository[BroadcastDocument, BroadcastUpdate]):
    table = BroadcastRow
    document_model = BroadcastDocument
    update_model = BroadcastUpdate
    uses_object_id = True

    async def list_newest(self) -> list[BroadcastSummary]:
        """List broadcasts, newest first, without what they say."""
        rows = await self._rows(
            _counted(BroadcastSummary).order_by(_Row.created_at.desc()).limit(_LISTED)
        )
        return [BroadcastSummary.model_validate(dict(row)) for row in rows]

    async def detail(self, broadcast_id: str) -> BroadcastDetail | None:
        """Return one broadcast with what it says and what became of its people."""
        rows = await self._rows(_counted(BroadcastDetail).where(_Row.id == broadcast_id))
        return BroadcastDetail.model_validate(dict(rows[0])) if rows else None

    async def change_draft(
        self, broadcast_id: str, update: BroadcastUpdate
    ) -> BroadcastDocument | None:
        """Change a draft; None when it is not one, or not there."""
        return await self._update_one(
            update, _Row.id == broadcast_id, _Row.status == BroadcastStatus.DRAFT.value
        )

    async def delete_draft(self, broadcast_id: str) -> bool:
        return await self._remove(broadcast_id, _Row.status == BroadcastStatus.DRAFT.value)

    async def lock(self, broadcast_id: str) -> BroadcastDocument | None:
        """Read a broadcast that nobody can change until the caller's unit ends."""
        return await self._one(
            self._document_select().where(_Row.id == broadcast_id).with_for_update()
        )

    @unit_of_work
    async def start(self, broadcast_id: str, rule: AudienceRule) -> int:
        """Start a draft its caller holds the lock of, for everyone the rule reaches now; return how many."""
        now = datetime.now(UTC)
        await self._execute(
            sql_update(_Row)
            .where(_Row.id == broadcast_id)
            .values(
                status=BroadcastStatus.SENDING.value,
                rule=rule.model_dump(),
                started_at=now,
            )
        )
        people = select(literal(broadcast_id), UserRow.id).where(
            in_audience(rule, now), takes_topic(EmailTopic.NEWS)
        )
        return await self._rowcount(
            pg_insert(_Recipient).from_select(["broadcast_id", "user_id"], people)
        )

    async def move(
        self, broadcast_id: str, to: BroadcastStatus, *, from_: Sequence[BroadcastStatus]
    ) -> bool:
        """Change where a broadcast is, if it is still in one of from_."""
        ended = to in (BroadcastStatus.SENT, BroadcastStatus.CANCELLED)
        changed = await self._rowcount(
            sql_update(_Row)
            .where(_Row.id == broadcast_id, _Row.status.in_([status.value for status in from_]))
            .values(status=to.value, **({"finished_at": func.now()} if ended else {}))
        )
        return changed > 0

    async def sending_ids(self) -> list[str]:
        return await self._distinct("id", _Row.status == BroadcastStatus.SENDING.value)

    async def lock_sending(self, broadcast_id: str) -> BroadcastDocument | None:
        """Lock a broadcast for one run; None when another run holds it or it stopped sending."""
        return await self._one(
            self._document_select()
            .where(_Row.id == broadcast_id, _Row.status == BroadcastStatus.SENDING.value)
            .with_for_update(skip_locked=True)
        )

    async def next_waiting(self, broadcast: BroadcastDocument, limit: int) -> list[NextPerson]:
        """Return who is next: the most recently seen first, whose interest vouches for the sender.

        The rule is asked as of the start: whoever paid or came back since is out, whoever only
        grew older stays.
        """
        if broadcast.rule is None or broadcast.started_at is None:
            raise ValueError("a broadcast that never started has nobody waiting")
        fits = in_audience(broadcast.rule, broadcast.started_at).label("fits")
        waiting = await self._rows(
            select(_Recipient.user_id, fits)
            .join(UserRow)
            .where(
                _Recipient.broadcast_id == broadcast.id,
                _Recipient.status == RecipientStatus.WAITING.value,
            )
            .order_by(last_seen().desc())
            .limit(limit)
        )
        return [NextPerson.model_validate(dict(row)) for row in waiting]

    async def anyone_waiting(self, broadcast_id: str) -> bool:
        waiting = exists().where(
            _Recipient.broadcast_id == broadcast_id,
            _Recipient.status == RecipientStatus.WAITING.value,
        )
        [found] = await self._scalars(select(waiting))
        return bool(found)

    async def settle(self, broadcast_id: str, user_id: str, status: RecipientStatus) -> None:
        await self._execute(
            sql_update(_Recipient)
            .where(_Recipient.broadcast_id == broadcast_id, _Recipient.user_id == user_id)
            .values(status=status.value, settled_at=func.now())
        )

    async def owed_since(self, broadcast_id: str, since: datetime) -> int:
        """Count the copies of a broadcast owed since an instant."""
        [owed] = await self._scalars(
            select(func.count()).where(
                _Recipient.broadcast_id == broadcast_id,
                _Recipient.status == RecipientStatus.OWED.value,
                _Recipient.settled_at >= since,
            )
        )
        return int(str(owed))


broadcast_repository = BroadcastRepository()
