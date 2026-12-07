"""An outside app asking GAIA: its message enters a conversation as any chat surface's does, and its answer is read off the log."""

from uuid import uuid4

from app.constants.chat import ConversationSource
from app.models.conversation_log_models import LoggedEntry, UserMessage
from app.models.conversation_send_models import (
    AskAnswer,
    AskFailed,
    AskPending,
    AskRefusal,
    AskReplied,
    SendMessageRequest,
)
from app.models.user_models import AuthenticatedUser
from app.services.conversation.outcome import await_outcome, last_answer
from app.services.conversation.ports import ConversationLog
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.send import submit_message
from app.utils.errors import ConversationNotFoundError


async def ask(
    user: AuthenticatedUser, text: str, conversation_id: str | None, wait: float
) -> AskAnswer | AskRefusal:
    """Send text into the user's conversation, a new one when conversation_id is None, and answer within wait seconds."""
    if conversation_id is None:
        conversation_id = str(uuid4())
    else:
        try:
            await runtime_ports().log.state(conversation_id, user.user_id)
        except ConversationNotFoundError:
            return AskRefusal.UNKNOWN_CONVERSATION
    accepted = await submit_message(
        conversation_id,
        user,
        SendMessageRequest(message_id=uuid4().hex, text=text),
        ConversationSource.MCP,
    )
    return await read_answer(user.user_id, conversation_id, accepted.seq, wait)


async def read_answer(
    user_id: str, conversation_id: str, seq: int, wait: float
) -> AskAnswer | AskRefusal:
    """Answer what GAIA made of the outside app's message at seq, waiting up to wait seconds for it to settle."""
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
    if outcome.failure is not None:
        return AskFailed(
            conversation_id=conversation_id, seq=seq, reply=outcome.text, failure=outcome.failure
        )
    return AskReplied(conversation_id=conversation_id, seq=seq, reply=outcome.text)


def _asked_by_an_app(logged: LoggedEntry) -> bool:
    return isinstance(logged.entry, UserMessage) and logged.entry.surface is ConversationSource.MCP


async def _pending(
    log: ConversationLog, conversation_id: str, user_id: str, asked: LoggedEntry
) -> AskPending:
    """Return what GAIA has said so far, and whether the work it caused waits on the user's approval."""
    state = await log.state(conversation_id, user_id)
    _, reply = last_answer(
        asked.entry.id, await log.read_after(conversation_id, user_id, asked.seq)
    )
    return AskPending(
        conversation_id=conversation_id,
        seq=asked.seq,
        reply=reply.text if reply is not None else "",
        awaiting_approval=any(
            work.pending_approvals for work in state.work if asked.entry.id in work.answers
        ),
    )
