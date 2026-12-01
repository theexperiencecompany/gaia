"""A typed yes or no aimed at approvals that closed before the user answered them in chat."""

import itertools

from app.constants.chat import BOT_CONVERSATION_SOURCES
from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.models.conversation_log_models import ApprovalRequested, LoggedEntry, UserMessage
from app.services.conversation.ports import ConversationLog
from app.services.hil.reply_grammar import read_plain_reply


async def answers_closed_approvals(
    log: ConversationLog, conversation_id: str, user_id: str, first: LoggedEntry
) -> bool:
    """Return whether first is a bot user's prompt-grammar reply to approvals asked since they last spoke.

    The caller has read that none is open, so each of them closed elsewhere: decided on the web,
    expired, or withdrawn by the agent.
    """
    message = first.entry
    if not isinstance(message, UserMessage) or message.surface not in BOT_CONVERSATION_SOURCES:
        return False
    since = max(0, first.seq - 1 - RECENT_TURNS_LOOKBACK_SEQS)
    entries = await log.read_after(conversation_id, user_id, since)
    unanswered: list[ApprovalRequested] = []
    for logged in itertools.takewhile(lambda logged: logged.seq < first.seq, entries):
        match logged.entry:
            case ApprovalRequested() as request:
                unanswered.append(request)
            case UserMessage():
                unanswered.clear()
    if not unanswered:
        return False
    numbers = {request.number for request in unanswered if request.number is not None}
    return read_plain_reply(message.text, numbers) is not None
