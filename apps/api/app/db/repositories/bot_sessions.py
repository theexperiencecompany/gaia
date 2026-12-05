"""Repository for the bot_sessions table: the platform-thread to conversation mapping.

Global, keyed by a UNIQUE session_key. claim_session is an atomic get-or-create: the
conversation_id is written only by the insert, so two racing first messages can never fork a
session. A session's delivery (how far its bot delivered the conversation) is composed from the
delivery columns and the bot_session_owed_reactions rows, in the one statement that reads it.
"""

from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import (
    ColumnClause,
    ColumnElement,
    Text,
    delete,
    exists,
    func,
    literal,
    literal_column,
    or_,
    select,
    tuple_,
    update as sql_update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.engine import RowMapping

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.conversations import BotSessionOwedReactionRow, BotSessionRow
from app.db.unit_of_work import unit_of_work
from app.models.bot_models import (
    BotDelivery,
    BotSessionDocument,
    BotSessionUpdate,
    MessageReaction,
    OwedReaction,
    PartialReply,
)
from app.utils.errors import AppError
from shared.py.ids import new_object_id

#: Suffix a retired key derivation gave channel-less sessions; only pre-fix rows carry it.
#: app.scripts.merge_legacy_dm_bot_sessions retires them, and this constant goes with it.
LEGACY_DM_SESSION_KEY_SUFFIX = ":dm"

_DELIVERY = "delivery"
_OWED_REACTIONS = "owed_reactions"
_Reaction = BotSessionOwedReactionRow
#: The enclosing statement's bot_sessions.id, named outright: a child subquery in an INSERT's or
#: UPDATE's RETURNING list is not auto-correlated, and would otherwise join bot_sessions itself.
_OUTER_SESSION_ID: ColumnClause[str] = literal_column(f"{BotSessionRow.__tablename__}.id", Text)
#: The delivery columns, all cleared when a session forgets what it owed.
_NO_DELIVERY: dict[str, object] = {
    "delivered_seq": None,
    "owed_seq": None,
    "partial_reply_id": None,
    "partial_reply_bubbles": None,
    "partial_reply_open_message_ids": None,
}


def _owed_reactions_subquery() -> ColumnElement[object]:
    reaction = func.jsonb_build_object(
        "message_id", _Reaction.message_id, "emoji", _Reaction.emoji, "owed_at", _Reaction.owed_at
    )
    return (
        select(func.jsonb_agg(reaction, type_=JSONB))
        .where(_Reaction.session_id == _OUTER_SESSION_ID)
        .scalar_subquery()
        .label(_OWED_REACTIONS)
    )


def _sessions_of(conversation_id: str) -> ColumnElement[bool]:
    return BotSessionRow.conversation_id == conversation_id


class BotSessionsRepository(PostgresRepository[BotSessionDocument, BotSessionUpdate]):
    table = BotSessionRow
    document_model = BotSessionDocument
    update_model = BotSessionUpdate
    uses_object_id = True
    # claim_session stamps the message's own time on created_at and updated_at.
    auto_stamp_timestamps = False
    composed_fields = frozenset({_DELIVERY})

    def _document_columns(self) -> list[ColumnElement[object]]:
        return [
            *super()._document_columns(),
            *(self._column(name) for name in _NO_DELIVERY),
            _owed_reactions_subquery(),
        ]

    def _to_model(self, row: RowMapping) -> BotSessionDocument:
        fields: dict[str, object] = {
            name: row[name]
            for name in BotSessionDocument.model_fields
            if name not in self.composed_fields
        }
        if row["delivered_seq"] is not None:
            partial = (
                None
                if row["partial_reply_id"] is None
                else PartialReply(
                    reply_id=row["partial_reply_id"],
                    bubbles=row["partial_reply_bubbles"],
                    open_message_ids=row["partial_reply_open_message_ids"],
                )
            )
            fields[_DELIVERY] = BotDelivery(
                delivered_seq=row["delivered_seq"],
                owed_seq=row["owed_seq"],
                partial_reply=partial,
                owed_reactions=[
                    OwedReaction.model_validate(owed) for owed in row[_OWED_REACTIONS] or []
                ],
            )
        return BotSessionDocument.model_validate(fields)

    async def _set_where(self, values: dict[str, object], *where: ColumnElement[bool]) -> int:
        return await self._rowcount(sql_update(BotSessionRow).where(*where).values(values))

    async def _start_delivery(
        self, conversation_id: str, *, delivered_seq: int, owed_seq: int
    ) -> None:
        """Start the bot's cursor on the conversation's session when it has none yet."""
        await self._set_where(
            {"delivered_seq": delivered_seq, "owed_seq": owed_seq},
            _sessions_of(conversation_id),
            BotSessionRow.delivered_seq.is_(None),
        )

    async def claim_session(
        self,
        *,
        session_key: str,
        platform: str,
        platform_user_id: str,
        channel_id: str | None,
        candidate_conversation_id: str,
        timestamp: datetime,
    ) -> BotSessionDocument:
        """Reuse or create the session for session_key in one statement.

        On an existing session the stored conversation_id is returned and the candidate is
        discarded; on a fresh session the candidate is inserted. timestamp is the message's
        time, the session's last use.
        """
        seen = {
            "platform": platform,
            "platform_user_id": platform_user_id,
            "channel_id": channel_id,
            "updated_at": timestamp,
        }
        statement = (
            pg_insert(BotSessionRow)
            .values(
                id=new_object_id(),
                session_key=session_key,
                conversation_id=candidate_conversation_id,
                created_at=timestamp,
                **seen,
            )
            .on_conflict_do_update(index_elements=[BotSessionRow.session_key], set_=seen)
            .returning(*self._document_columns())
        )
        session = await self._one(statement)
        if session is None:
            raise AppError(message="bot session upsert returned no row")
        return session

    async def get_by_session_key(self, session_key: str) -> BotSessionDocument | None:
        """Return the session on this key, or None: read-only, never mints one on a miss."""
        return await self._find_one(BotSessionRow.session_key == session_key)

    async def get_by_conversation_id(self, conversation_id: str) -> BotSessionDocument | None:
        """Return the bot session for this conversation, or None for a non-bot conversation."""
        return await self._find_one(_sessions_of(conversation_id))

    async def list_sessions(self, *, platform: str | None = None) -> list[BotSessionDocument]:
        """Every session, optionally on one platform: the offline repair scans."""
        where = () if platform is None else (BotSessionRow.platform == platform,)
        return await self._find(*where)

    async def list_legacy_dm_sessions(
        self, *, platform: str | None = None
    ) -> list[BotSessionDocument]:
        """Every session still keyed with the retired :dm suffix.

        Anchored at the end of the key on purpose: a live Slack or Discord channel id can
        CONTAIN dm, and rewriting one of those would fork the very chat this repairs.
        """
        where = [BotSessionRow.session_key.endswith(LEGACY_DM_SESSION_KEY_SUFFIX, autoescape=True)]
        if platform is not None:
            where.append(BotSessionRow.platform == platform)
        return await self._find(*where)

    async def rename_session_key(
        self, *, session_key: str, new_session_key: str, channel_id: str
    ) -> bool:
        """Move a session onto a different key, restamping its channel; False if unmatched.

        Safe only against a key nothing else holds: the caller checks that first.
        """
        renamed = await self._set_where(
            {"session_key": new_session_key, "channel_id": channel_id},
            BotSessionRow.session_key == session_key,
        )
        return renamed > 0

    async def repoint_conversation(self, *, session_key: str, conversation_id: str) -> bool:
        """Point an existing session at a different conversation, forgetting what it owed; False when unmatched."""
        async with unit_of_work():
            await self._rowcount(
                delete(_Reaction).where(
                    _Reaction.session_id.in_(
                        select(BotSessionRow.id).where(BotSessionRow.session_key == session_key)
                    )
                )
            )
            repointed = await self._set_where(
                {"conversation_id": conversation_id, **_NO_DELIVERY},
                BotSessionRow.session_key == session_key,
            )
        return repointed > 0

    async def owe_delivery(
        self, conversation_id: str, *, first_seq: int, last_seq: int
    ) -> BotSessionDocument | None:
        """Record entries first_seq..last_seq as logged for the conversation's bot to render; None for a non-bot one.

        The first entry ever owed starts the bot's cursor just before it.
        """
        async with unit_of_work():
            await self._start_delivery(
                conversation_id, delivered_seq=first_seq - 1, owed_seq=last_seq
            )
            return await self._update_columns(
                {"owed_seq": func.greatest(BotSessionRow.owed_seq, last_seq)},
                _sessions_of(conversation_id),
            )

    async def owe_reaction(
        self, conversation_id: str, *, seq: int, reaction: OwedReaction
    ) -> BotSessionDocument | None:
        """Record a reaction put on the user message at seq for the bot to place; None for a non-bot conversation.

        A first owed thing starts the bot's cursor just before the message, like a first entry.
        The same reaction owed twice on one message is held once.
        """
        owe = (
            pg_insert(_Reaction)
            .from_select(
                ["session_id", "message_id", "emoji", "owed_at"],
                select(
                    BotSessionRow.id,
                    literal(reaction.message_id, _Reaction.message_id.type),
                    literal(reaction.emoji, _Reaction.emoji.type),
                    literal(reaction.owed_at, _Reaction.owed_at.type),
                ).where(_sessions_of(conversation_id)),
            )
            .on_conflict_do_nothing()
        )
        async with unit_of_work():
            await self._start_delivery(conversation_id, delivered_seq=seq - 1, owed_seq=0)
            await self._rowcount(owe)
            return await self.get_by_conversation_id(conversation_id)

    async def record_delivered(
        self,
        conversation_id: str,
        *,
        platform: str,
        delivered_seq: int,
        partial_reply: PartialReply | None,
        placed_reactions: Sequence[MessageReaction] = (),
    ) -> bool:
        """Settle the reactions the bot placed, then move its cursor to what it delivered; False for a cursor behind.

        A placed reaction is settled even by a report behind the cursor: a second bot overlapping
        a deploy may report late, and what it placed is on the platform all the same.
        """
        session = (_sessions_of(conversation_id), BotSessionRow.platform == platform)
        async with unit_of_work():
            if placed_reactions:
                await self._rowcount(
                    delete(_Reaction).where(
                        _Reaction.session_id.in_(select(BotSessionRow.id).where(*session)),
                        tuple_(_Reaction.message_id, _Reaction.emoji).in_(
                            [(placed.message_id, placed.emoji) for placed in placed_reactions]
                        ),
                    )
                )
            moved = await self._set_where(
                {
                    "delivered_seq": delivered_seq,
                    "owed_seq": func.coalesce(BotSessionRow.owed_seq, 0),
                    "partial_reply_id": None if partial_reply is None else partial_reply.reply_id,
                    "partial_reply_bubbles": (
                        None if partial_reply is None else partial_reply.bubbles
                    ),
                    "partial_reply_open_message_ids": (
                        None if partial_reply is None else partial_reply.open_message_ids
                    ),
                },
                *session,
                or_(
                    BotSessionRow.delivered_seq.is_(None),
                    BotSessionRow.delivered_seq <= delivered_seq,
                ),
            )
        return moved > 0

    async def drop_owed_reactions_before(self, platform: str, before: datetime) -> int:
        """Drop the platform's reactions owed since before; return how many sessions held one."""
        dropped = await self._scalars(
            delete(_Reaction)
            .where(
                _Reaction.owed_at < before,
                _Reaction.session_id.in_(
                    select(BotSessionRow.id).where(BotSessionRow.platform == platform)
                ),
            )
            .returning(_Reaction.session_id)
        )
        return len(set(dropped))

    async def forget_delivery(self, conversation_id: str) -> None:
        """Drop the bot's cursor on a deleted conversation: nothing in it is owed any more."""
        async with unit_of_work():
            await self._rowcount(
                delete(_Reaction).where(
                    _Reaction.session_id.in_(
                        select(BotSessionRow.id).where(_sessions_of(conversation_id))
                    )
                )
            )
            await self._set_where(dict(_NO_DELIVERY), _sessions_of(conversation_id))

    async def list_owed(self, platform: str, limit: int) -> list[BotSessionDocument]:
        """Return the platform's sessions whose bot has not delivered everything logged for it."""
        return await self._find(
            BotSessionRow.platform == platform,
            # A session whose chat was deleted owes nothing until a message gives it a new one.
            BotSessionRow.conversation_id.is_not(None),
            or_(
                BotSessionRow.owed_seq > BotSessionRow.delivered_seq,
                exists().where(_Reaction.session_id == BotSessionRow.id),
            ),
            limit=limit,
        )

    async def delete_by_session_key(self, session_key: str) -> int:
        """Remove the session on this key, returning how many rows were deleted."""
        return await self._delete_where(BotSessionRow.session_key == session_key)

    async def delete_for_platform_user(self, *, platform: str, platform_user_id: str) -> int:
        """Remove every session (DM and channels) of one platform account, returning the count."""
        return await self._delete_where(
            BotSessionRow.platform == platform,
            BotSessionRow.platform_user_id == platform_user_id,
        )

    async def _update_columns(
        self, values: dict[str, object], *where: ColumnElement[bool]
    ) -> BotSessionDocument | None:
        return await self._one(
            sql_update(BotSessionRow)
            .where(*where)
            .values(values)
            .returning(*self._document_columns())
        )


bot_session_repository = BotSessionsRepository()
