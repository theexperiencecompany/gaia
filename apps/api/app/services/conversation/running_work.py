"""What GAIA has running for a user outside the chat they are in: workflow runs, to-do runs, other chats' work.

Each runs in a conversation of its own, whose log already holds its live work, so nothing registers
here: the list is a read of the user's conversations that have something unfinished.
"""

from dataclasses import dataclass
from datetime import datetime

from app.constants.chat import BOT_CONVERSATION_SOURCES
from app.constants.conversation import RUNNING_WORK_NAME_CHARS
from app.db.repositories.conversation_sweep import RunningHead, conversation_sweep_repository
from app.models.conversation_log_models import TodoWoke, UserMessage, WorkflowFired
from app.models.conversation_models import ConversationDocument
from app.utils.general_utils import clip_text


@dataclass(frozen=True)
class RunningWork:
    """One conversation's unfinished work, as the user would tell it from the others."""

    # The entry that caused it: one id from the moment it starts until its result is told.
    id: str
    conversation_id: str
    name: str
    started_at: datetime
    awaits_approval: bool


async def running_elsewhere(user_id: str, conversation_id: str) -> list[RunningWork]:
    """Return what the user has unfinished in every conversation but this one, oldest first."""
    running = await conversation_sweep_repository.list_running_of(user_id, besides=conversation_id)
    return [
        RunningWork(
            id=item.cause.entry.id,
            conversation_id=item.head.conversation_id,
            name=_name(item),
            started_at=item.cause.at,
            awaits_approval=bool(item.head.state.asking),
        )
        for item in running
    ]


def _name(running: RunningHead) -> str:
    """Name the work by what caused it; work a decision carried on goes by its chat."""
    chat = _chat_name(running.head.document)
    match running.cause.entry:
        case WorkflowFired(run=run):
            return f'workflow "{run.workflow.title}"'
        case TodoWoke(run=run):
            return f'to-do "{run.title}"'
        case UserMessage(text=text) if text.strip():
            return f'"{clip_text(" ".join(text.split()), RUNNING_WORK_NAME_CHARS)}" in {chat}'
        case _:
            return f"work in {chat}"


def _chat_name(chat: ConversationDocument) -> str:
    """Name a chat as its user finds it: by its app on a chat platform, by its title elsewhere."""
    if chat.source in BOT_CONVERSATION_SOURCES:
        return f"their {chat.source.display_name} chat"
    return f'the chat "{chat.description}"'
