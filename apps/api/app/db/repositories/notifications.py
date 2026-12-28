"""Repository for the notifications table and its per-channel delivery rows.

Global, addressed by notification_id (the app's uuid, which the document calls id; the row's own
id is an ObjectId-format id). The request a notification was sent from is flattened into the
request_* columns, and its channel outcomes live in notification_channels, whose primary key
(notification_id, channel_type) is what makes a channel's send claimable once. Both are composed
back into the document in the statement that reads it.
"""

from datetime import UTC, datetime
from typing import cast, override

from pydantic_core import to_jsonable_python
from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Text,
    exists,
    func,
    inspect,
    literal_column,
    null,
    or_,
    select,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.constants.notifications import DeliveryChannelType
from app.db.repositories.errors import RepositoryError
from app.db.repositories.postgres_base import DESCENDING, PostgresRepository
from app.db.tables.notifications import NotificationChannelRow, NotificationRow
from app.db.typed_sql import typed_sql
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import NotificationDetails
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationListFilters,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    NotificationUpdate,
)

_ID = "id"
_CHANNELS = "channels"
_REQUEST = "original_request"
_Channel = NotificationChannelRow
#: The enclosing statement's notification_id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated.
_OUTER_NOTIFICATION_ID: ColumnClause[str] = literal_column(
    f"{NotificationRow.__tablename__}.notification_id", Text
)
#: The request's columns, each read back into the NotificationRequest field it holds.
_REQUEST_COLUMNS = {
    "request_source": "source",
    "request_type": "type",
    "request_priority": "priority",
    "request_channels": "channels",
    "request_content": "content",
    "request_details": "details",
    "request_message_class": "message_class",
    "request_conversation_id": "conversation_id",
    "request_message": "message",
}
#: The details fields that name another row, each held in the column whose key clears it when
#: that row is deleted. The details JSON keeps the key, nulled, so a read knows the kind has it.
_DETAIL_REFERENCE_COLUMNS = {
    "todo_id": "request_todo_id",
    "workflow_id": "request_workflow_id",
    "reminder_id": "request_reminder_id",
    "approval_id": "request_approval_id",
    "conversation_id": "request_details_conversation_id",
}


_COLUMNS = inspect(NotificationRow).columns


def _channels_subquery() -> ColumnElement[object]:
    channel = func.jsonb_build_object(
        "channel_type",
        _Channel.channel_type,
        "status",
        _Channel.status,
        "delivered_at",
        _Channel.delivered_at,
        "error_message",
        _Channel.error_message,
        "skipped",
        _Channel.skipped,
    )
    return typed_sql(
        select(func.jsonb_agg(channel))
        .where(_Channel.notification_id == _OUTER_NOTIFICATION_ID)
        .scalar_subquery()
        .label(_CHANNELS)
    )


def _details_values(details: NotificationDetails | None) -> dict[str, object]:
    """Return the details JSON and the keyed column each id it names is stored in."""
    if details is None:
        return {"request_details": null()}
    stored = cast("dict[str, object]", to_jsonable_python(details))
    named = {field: stored[field] for field in _DETAIL_REFERENCE_COLUMNS if field in stored}
    return {
        "request_details": {**stored, **dict.fromkeys(named)},
        **{_DETAIL_REFERENCE_COLUMNS[field]: value for field, value in named.items()},
    }


def _details_of(row: RowMapping) -> dict[str, object] | None:
    """Return the stored details with each id read back from its keyed column."""
    stored = cast("dict[str, object] | None", row[_COLUMNS.request_details])
    if stored is None:
        return None
    return {
        **stored,
        **{
            field: row[_COLUMNS[column]]
            for field, column in _DETAIL_REFERENCE_COLUMNS.items()
            if field in stored
        },
    }


def _request_values(request: NotificationRequest) -> dict[str, object]:
    """Return the request_* column values a request is stored as; its id, user and time are the row's."""
    return {
        **dict.fromkeys(_DETAIL_REFERENCE_COLUMNS.values()),
        **_details_values(request.details),
        "request_source": request.source.value,
        "request_type": request.type.value,
        "request_priority": request.priority,
        # a value with no JSON form must raise, not be stored through a fallback
        "request_channels": to_jsonable_python(request.channels),  # NOSONAR python:S8966
        "request_content": to_jsonable_python(request.content),
        "request_message_class": request.message_class.value,
        "request_conversation_id": request.conversation_id,
        "request_message": request.message,
    }


def _user_filter(
    user_id: str,
    status: NotificationStatus | None,
    channel_type: DeliveryChannelType | None,
    notification_type: NotificationType | None,
    source: NotificationSourceEnum | None,
) -> list[ColumnElement[bool]]:
    where = [NotificationRow.user_id == user_id]
    if status is not None:
        where.append(NotificationRow.status == status.value)
    if channel_type is not None:
        where.append(
            exists().where(
                _Channel.notification_id == NotificationRow.notification_id,
                _Channel.channel_type == channel_type,
            )
        )
    if notification_type is not None:
        where.append(NotificationRow.request_type == notification_type.value)
    if source is not None:
        where.append(NotificationRow.request_source == source.value)
    return where


class NotificationRepository(PostgresRepository[NotificationRecord, NotificationUpdate]):
    table = NotificationRow
    document_model = NotificationRecord
    update_model = NotificationUpdate
    uses_object_id = True
    identity_field = "notification_id"
    composed_fields = frozenset({_ID, _CHANNELS, _REQUEST})

    @override
    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            self._column("notification_id"),
            *(self._column(name) for name in _REQUEST_COLUMNS),
            *(self._column(name) for name in _DETAIL_REFERENCE_COLUMNS.values()),
            _channels_subquery(),
        ]

    @override
    def _to_model(self, row: RowMapping) -> NotificationRecord:
        fields: dict[str, object] = {
            name: row[name]
            for name in NotificationRecord.model_fields
            if name not in self.composed_fields
        }
        request: dict[str, object] = {
            field: row[column] for column, field in _REQUEST_COLUMNS.items()
        }
        request.update(
            details=_details_of(row),
            id=row[_COLUMNS.notification_id],
            user_id=row[_COLUMNS.user_id],
            created_at=row[_COLUMNS.created_at],
        )
        fields.update(
            id=row[_COLUMNS.notification_id],
            channels=row[_CHANNELS] or [],
            original_request=request,
        )
        return NotificationRecord.model_validate(fields)

    @override
    def _row_values(self, doc: NotificationRecord) -> dict[str, object]:
        return {
            **self._dump(doc),
            "status": doc.status.value,
            "notification_id": doc.id,
            **_request_values(doc.original_request),
        }

    async def _insert_channels(
        self, notification_id: str, channels: list[ChannelDeliveryStatus]
    ) -> None:
        if channels:
            await self._rowcount(
                pg_insert(_Channel).values(
                    [
                        {
                            "notification_id": notification_id,
                            **channel.model_dump(),
                            "status": channel.status.value,
                        }
                        for channel in channels
                    ]
                )
            )

    @unit_of_work
    @override
    async def _insert(self, doc: NotificationRecord) -> NotificationRecord:
        await super()._insert(doc)
        await self._insert_channels(doc.id, doc.channels)
        stored = await self._fetch(doc.id)
        if stored is None:
            raise RepositoryError(f"notification {doc.id} vanished inside its own insert")
        return stored

    async def get_for_user(
        self, notification_id: str, user_id: str | None
    ) -> NotificationRecord | None:
        """Return the notification, pinned to user_id when given."""
        where = [self._identity_is(notification_id)]
        if user_id is not None:
            where.append(NotificationRow.user_id == user_id)
        return await self._find_one(*where)

    @unit_of_work
    async def insert_if_absent(self, record: NotificationRecord) -> bool:
        """Store record unless a notification with its id exists; True when this call stored it."""
        # pragma: no mutate start — notification_id is the only key a fresh row id can conflict on
        statement = self._insert_statement(record).on_conflict_do_nothing(
            index_elements=[NotificationRow.notification_id]
        )
        # pragma: no mutate end
        stored = await self._rowcount(statement) > 0
        if stored:
            await self._insert_channels(record.id, record.channels)
        return stored

    async def claim_channel(self, notification_id: str, channel_type: DeliveryChannelType) -> bool:
        """Record a send on channel_type as started; False when one already was, so it is not repeated."""
        # pragma: no mutate start — the primary key is the only conflict a claim can meet
        statement = (
            pg_insert(_Channel)
            .values(
                notification_id=notification_id,
                channel_type=channel_type,
                status=NotificationStatus.PENDING.value,
            )
            .on_conflict_do_nothing(
                index_elements=[_Channel.notification_id, _Channel.channel_type]
            )
        )
        # pragma: no mutate end
        return await self._rowcount(statement) > 0

    async def record_channel(self, notification_id: str, outcome: ChannelDeliveryStatus) -> None:
        """Replace a claimed channel's row with how its send ended."""
        await self._rowcount(
            sql_update(_Channel)
            .where(
                _Channel.notification_id == notification_id,
                _Channel.channel_type == outcome.channel_type,
            )
            .values(
                status=outcome.status.value,
                delivered_at=outcome.delivered_at,
                error_message=outcome.error_message,
                skipped=outcome.skipped,
            )
        )

    async def record_content(self, notification_id: str, content: NotificationContent) -> None:
        """Store the notification's content as it now stands (an action marked executed)."""
        await self._rowcount(
            sql_update(NotificationRow)
            .where(self._identity_is(notification_id))
            .values(request_content=content.model_dump(mode="json"))
        )

    async def list_for_user(
        self,
        user_id: str,
        *,
        filters: NotificationListFilters | None = None,
    ) -> list[NotificationRecord]:
        """Return one page of the user's notifications, newest first."""
        f = filters or NotificationListFilters()
        return await self._find(
            *_user_filter(user_id, f.status, f.channel_type, f.notification_type, f.source),
            sort=[("created_at", DESCENDING)],
            limit=f.limit,
            skip=f.offset,
        )

    async def count_for_user(
        self,
        user_id: str,
        *,
        status: NotificationStatus | None = None,
        channel_type: DeliveryChannelType | None = None,
    ) -> int:
        """Count the user's notifications, optionally in one status or on one channel."""
        return await self._count(*_user_filter(user_id, status, channel_type, None, None))

    async def mark_all_read_for_user(
        self, user_id: str, *, channel_type: DeliveryChannelType | None = None
    ) -> int:
        """Mark every DELIVERED notification for a user as READ in one statement; returns the count."""
        now = datetime.now(UTC)  # pragma: no mutate — naive reads as local
        return await self._rowcount(
            sql_update(NotificationRow)
            .where(*_user_filter(user_id, NotificationStatus.DELIVERED, channel_type, None, None))
            .values(status=NotificationStatus.READ.value, read_at=now)
        )

    async def delete_for_conversation(self, conversation_id: str, *, user_id: str) -> int:
        """Drop the user's notifications about one conversation, with their channel rows; returns the count."""
        return await self._delete_where(
            NotificationRow.user_id == user_id,
            or_(
                NotificationRow.request_conversation_id == conversation_id,
                NotificationRow.request_details_conversation_id == conversation_id,
            ),
        )

    async def delete_all_for_user(self, user_id: str) -> int:
        """Drop every notification of one user, with its channel rows; returns the count.

        The UI review seed's way to start from a fixed set; nothing in the product calls it.
        """
        return await self._delete_where(NotificationRow.user_id == user_id)


notification_repository = NotificationRepository()
