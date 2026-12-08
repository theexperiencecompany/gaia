"""An outside app asking GAIA: its message enters a conversation as any chat surface's does, and its answer is read off the log."""

from uuid import uuid4

from app.constants.chat import ConversationSource
from app.db.repositories.conversations import conversation_repository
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
from app.services.hil.connected_app import approval_link
from app.utils.errors import ConversationNotFoundError


async def ask(
    user: AuthenticatedUser, grant_id: str, text: str, conversation_id: str | None, wait: float
) -> AskAnswer | AskRefusal:
    """Send the app's text into a conversation it opened, a new one when conversation_id is None, and answer within wait seconds."""
    if conversation_id is None:
        conversation_id = str(uuid4())
    elif not await _opened_by(grant_id, conversation_id, user.user_id):
        return AskRefusal.UNKNOWN_CONVERSATION
    accepted = await submit_message(
        conversation_id,
        user,
        SendMessageRequest(message_id=uuid4().hex, text=text),
        ConversationSource.MCP,
        connected_app_grant_id=grant_id,
    )
    return await _answer(user.user_id, conversation_id, accepted.seq, wait)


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
    if outcome.failure is not None:
        return AskFailed(
            conversation_id=conversation_id, seq=seq, reply=outcome.text, failure=outcome.failure
        )
    return AskReplied(conversation_id=conversation_id, seq=seq, reply=outcome.text)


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
    _, reply = last_answer(
        asked.entry.id, await log.read_after(conversation_id, user_id, asked.seq)
    )
    return AskPending(
        conversation_id=conversation_id,
        seq=asked.seq,
        reply=reply.text if reply is not None else "",
        approvals=[
            approval_link(approval_id, conversation_id)
            for work in state.work
            if asked.entry.id in work.answers
            for approval_id in work.pending_approvals
        ],
    )
