"""An outside app asking GAIA: its message enters a conversation as any chat surface's does, and its answer is read off the log."""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import uuid4

from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    StoredEffect,
    app_scope,
    call_digest,
)
from app.constants.chat import ConversationSource
from app.constants.connected_apps import ASK_GAIA_TOOL_NAME
from app.db.repositories.conversations import conversation_repository
from app.models.conversation_log_models import LoggedEntry, Reply, UserMessage
from app.models.conversation_send_models import (
    AskAnswer,
    AskFailed,
    AskPending,
    AskRefusal,
    AskReplied,
    MessageAccepted,
    SendMessageRequest,
)
from app.models.user_models import AuthenticatedUser
from app.services.conversation.outcome import await_outcome, said_to
from app.services.conversation.ports import ConversationLog
from app.services.conversation.reply_text import screen_bubbles
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.send import submit_message
from app.services.hil.connected_app import approval_link
from app.utils.errors import ConversationNotFoundError


async def ask(
    user: AuthenticatedUser,
    grant_id: str,
    text: str,
    conversation_id: str | None,
    wait: float,
    idempotency_key: str | None = None,
) -> AskAnswer | AskRefusal:
    """Send the app's text into a conversation it opened, a new one when conversation_id is None, and answer within wait seconds.

    A retry under the first ask's idempotency_key answers that ask's message instead of sending
    again; the claim raises EffectKeyReused or EffectInterrupted as execute's does.
    """
    if conversation_id is not None and not await _opened_by(
        grant_id, conversation_id, user.user_id
    ):
        return AskRefusal.UNKNOWN_CONVERSATION
    send = _Send(user, grant_id, text, conversation_id)
    if idempotency_key is None:
        accepted = await send.submit()
    else:
        accepted = await send.once(idempotency_key)
    return await _answer(user.user_id, accepted.conversation_id, accepted.seq, wait)


@dataclass(frozen=True)
class _Send:
    """One ask's message, sent into its conversation as the app's."""

    user: AuthenticatedUser
    grant_id: str
    text: str
    conversation_id: str | None

    async def submit(self) -> MessageAccepted:
        return await submit_message(
            self.conversation_id or str(uuid4()),
            self.user,
            SendMessageRequest(message_id=uuid4().hex, text=self.text),
            ConversationSource.MCP,
            connected_app_grant_id=self.grant_id,
        )

    async def once(self, idempotency_key: str) -> MessageAccepted:
        """Send under the app's idempotency key: a repeat returns the first send, a failed send gives the key back."""
        claim = EffectClaim(
            scope=app_scope(self.grant_id, self.user.user_id),
            call_id=idempotency_key,
            call_digest=call_digest(
                ASK_GAIA_TOOL_NAME,
                {"message": self.text, "conversation_id": self.conversation_id},
                None,
            ),
        )
        earlier = await claim.take()
        if earlier is not None:
            return MessageAccepted.model_validate(earlier.output)
        try:
            accepted = await self.submit()
        except Exception:
            # A refused or failed send gives the key back, as a failed execute call does.
            await claim.release()
            raise
        await claim.keep(StoredEffect.of(ASK_GAIA_TOOL_NAME, accepted, None))
        return accepted


async def read_answer(
    user_id: str, grant_id: str, conversation_id: str, seq: int, wait: float
) -> AskAnswer | AskRefusal:
    """Answer what GAIA made of the app's message at seq, waiting up to wait seconds for it to settle."""
    if not await _opened_by(grant_id, conversation_id, user_id):
        return AskRefusal.UNKNOWN_CONVERSATION
    return await _answer(user_id, conversation_id, seq, wait)


async def _answer(
    user_id: str, conversation_id: str, seq: int, wait: float
) -> AskAnswer | AskRefusal:
    """Answer from the log of a conversation the app opened, its message at seq."""
    log = runtime_ports().log
    try:
        after = await log.read_after(conversation_id, user_id, seq - 1)
    except ConversationNotFoundError:
        return AskRefusal.UNKNOWN_CONVERSATION
    asked = after[0] if after and after[0].seq == seq else None
    if asked is None or not _asked_by_an_app(asked):
        return AskRefusal.UNKNOWN_MESSAGE
    try:
        outcome = await await_outcome(log, conversation_id, user_id, asked, wait)
    except TimeoutError:
        return await _pending(log, conversation_id, user_id, asked)
    reply = _as_text(outcome.said, conversation_id)
    if outcome.failure is not None:
        return AskFailed(
            conversation_id=conversation_id, seq=seq, reply=reply, failure=outcome.failure
        )
    return AskReplied(conversation_id=conversation_id, seq=seq, reply=reply)


def _as_text(replies: Sequence[Reply], conversation_id: str) -> str:
    """Return the replies as one text, holding the bubbles the user reads in the chat."""
    links = runtime_ports().links
    return "\n\n".join(
        bubble for reply in replies for bubble in screen_bubbles(reply.text, conversation_id, links)
    )


async def _opened_by(grant_id: str, conversation_id: str, user_id: str) -> bool:
    """Whether the app holding grant_id opened the conversation; another app's, or the user's own chat, is not its to read."""
    opener = await conversation_repository.connected_app_grant_id(conversation_id, user_id=user_id)
    return opener == grant_id


def _asked_by_an_app(logged: LoggedEntry) -> bool:
    return isinstance(logged.entry, UserMessage) and logged.entry.surface is ConversationSource.MCP


async def _pending(
    log: ConversationLog, conversation_id: str, user_id: str, asked: LoggedEntry
) -> AskPending:
    """Return what GAIA has said so far, and the approvals the work it caused waits on."""
    state = await log.state(conversation_id, user_id)
    entries = await log.read_after(conversation_id, user_id, asked.seq)
    return AskPending(
        conversation_id=conversation_id,
        seq=asked.seq,
        reply=_as_text(said_to(asked.entry.id, asked.seq, entries), conversation_id),
        approvals=[
            approval_link(approval_id, conversation_id)
            for work in state.work
            if asked.entry.id in work.answers
            for approval_id in work.pending_approvals
        ],
    )
