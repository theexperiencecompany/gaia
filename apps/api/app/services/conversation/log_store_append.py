"""Appending to the conversation log: seq order and the fold, committed by one guarded write of the head."""

import asyncio
from enum import Enum, auto
from functools import partial
import random

from app.constants.chat import (
    CONVERSATION_APPEND_JITTER_SECONDS,
    CONVERSATION_APPEND_MAX_ATTEMPTS,
    ConversationSource,
    SourceCategory,
)
from app.db.repositories.conversation_log_append import LogHead
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    ConversationState,
    Entry,
    LoggedEntry,
    Notice,
    Rejected,
    Reply,
    ReplySettled,
    StepClaim,
    StopRequested,
    TodoWoke,
    UserMessage,
    WaitMet,
    WorkFinished,
    WorkflowFired,
    WorkStarted,
)
from app.services.conversation.log_store_base import LogStoreBase
from app.services.conversation.log_store_hint import publish_hint
from app.services.conversation.phone_ring import ring_for_reply
from app.services.conversation.ports import Alongside, Appended, ClaimLost, EntryRejected
from app.services.conversation.reducer import reduce, stamped
from app.services.timeline.chat import record_logged
from app.utils.errors import ConversationStoreError
from shared.py.conversation_wire import ReplyOutcome

_JITTER = random.SystemRandom()


class _News(Enum):
    """Why an entry marks its conversation unread."""

    #: Told beside the reply: a Notice, or an approval, whose own message rings the phone.
    TOLD = auto()
    #: A reply to no message of the user's: work that finished.
    UPDATE = auto()
    #: A reply to a message sent from the phone, which may be locked by now.
    PHONE_REPLY = auto()


class LogAppends(LogStoreBase):
    """Store each entry at the next seq, once per id, stamped with the clock."""

    async def append(
        self,
        conversation_id: str,
        user_id: str,
        entry: Entry,
        *,
        alongside: Alongside | None = None,
    ) -> Appended:
        """Store entry at the next seq; the same id again returns the stored entry as a duplicate, with the current state and no effects."""
        return await self._append(conversation_id, user_id, entry, epoch=None, alongside=alongside)

    async def append_fenced(self, claim: StepClaim, entry: Entry) -> Appended:
        """Append only while claim holds the current epoch; raise ClaimLost otherwise."""
        return await self._append(claim.conversation_id, claim.user_id, entry, epoch=claim.epoch)

    @unit_of_work
    async def _commit(
        self,
        head: LogHead,
        logged: LoggedEntry,
        state: ConversationState,
        *,
        epoch: int | None,
        unread: bool,
        alongside: Alongside | None,
    ) -> bool:
        """Commit the entry if the head has not moved, with what the caller writes alongside it."""
        committed = await self._repository.commit_log_entry(
            head, logged, state, epoch=epoch, unread=unread
        )
        if committed:
            await record_logged(head.conversation_id, head.user_id, head.source, logged)
        if committed and alongside is not None:
            await alongside()
        if committed:
            # A caller's unit may still roll the entry back: raise the hint once it lands.
            current_unit().after_commit(
                partial(publish_hint, head.conversation_id, head.user_id, logged, state)
            )
        return committed

    async def _append(
        self,
        conversation_id: str,
        user_id: str,
        entry: Entry,
        *,
        epoch: int | None,
        alongside: Alongside | None = None,
    ) -> Appended:
        news = await self._news(conversation_id, user_id, entry)
        for _ in range(CONVERSATION_APPEND_MAX_ATTEMPTS):
            head = await self._head(conversation_id, user_id, entry.id)
            if epoch is not None and head.holder != epoch:
                raise ClaimLost
            seq = head.known.get(entry.id)
            if seq is not None:
                return await self._duplicate(head, seq)
            logged = LoggedEntry(
                seq=head.log_head + 1, at=self._clock(), entry=stamped(head.state, entry)
            )
            result = reduce(head.state, logged)
            if isinstance(result, Rejected):
                raise EntryRejected(result.reason)
            committed = await self._commit(
                head,
                logged,
                result.state,
                epoch=epoch,
                unread=news is not None,
                alongside=alongside,
            )
            if committed:
                if isinstance(logged.entry, ReplySettled) and news is not None:
                    # A crash before this loses the ring alone: the chat is unread all the same.
                    await ring_for_reply(
                        conversation_id,
                        user_id,
                        logged.entry,
                        answers_phone=news is _News.PHONE_REPLY,
                    )
                return Appended(
                    logged=logged,
                    previous=head.state,
                    state=result.state,
                    effects=result.effects,
                    duplicate=False,
                )
            await asyncio.sleep(_JITTER.uniform(0, CONVERSATION_APPEND_JITTER_SECONDS))
        raise ConversationStoreError(
            message=f"append to conversation {conversation_id} lost every conditional write",
            why=f"the head moved under each of {CONVERSATION_APPEND_MAX_ATTEMPTS} attempts",
            meta={"conversation_id": conversation_id},
        )

    async def _news(self, conversation_id: str, user_id: str, entry: Entry) -> _News | None:
        """Return why entry marks the conversation unread; None when the user asked for it here or it is no news.

        A todo's write-up never does: its chat is reached from the todo, so it carries no unread dot.
        """
        match entry:
            case Notice():
                return _News.TOLD
            case ApprovalRequested():
                # A chat app asks in its own chat, and GAIA's own work is told where the user is reached.
                source = await self._repository.get_source(conversation_id, user_id=user_id)
                in_app = SourceCategory.from_source(source) is SourceCategory.UI
                return _News.TOLD if in_app else None
            case ReplySettled(outcome=ReplyOutcome.ANSWERED | ReplyOutcome.FAILED, answers=answers):
                answered = await self._repository.read_log(
                    conversation_id, user_id=user_id, ids=list(answers)
                )
                asked = [
                    logged.entry
                    for logged in answered or ()
                    if isinstance(logged.entry, UserMessage | TodoWoke)
                ]
                if any(
                    isinstance(message, UserMessage)
                    and message.surface is ConversationSource.MOBILE
                    for message in asked
                ):
                    return _News.PHONE_REPLY
                finished = not asked and entry.outcome is ReplyOutcome.ANSWERED
                return _News.UPDATE if finished else None
            case (
                UserMessage()
                | StopRequested()
                | BargeIn()
                | WorkflowFired()
                | TodoWoke()
                | WorkStarted()
                | ApprovalDecided()
                | WorkFinished()
                | Reply()
                | ReplySettled()
                | WaitMet()
            ):
                pass
        return None

    async def _duplicate(self, head: LogHead, seq: int) -> Appended:
        """Return the entry already stored at seq: a duplicate changes nothing, so it carries the current state and no effects."""
        entries = await self._repository.read_log(
            head.conversation_id, user_id=head.user_id, after_seq=seq - 1, through_seq=seq
        )
        if not entries or entries[-1].seq != seq:
            raise ConversationStoreError(
                message=f"seq {seq} of conversation {head.conversation_id} holds no log entry",
                meta={"conversation_id": head.conversation_id, "seq": seq},
            )
        return Appended(
            logged=entries[-1], previous=head.state, state=head.state, effects=(), duplicate=True
        )
