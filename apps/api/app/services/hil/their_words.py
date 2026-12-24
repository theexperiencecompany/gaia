"""What the user themselves said for a task's run: the words that may let a call run unasked.

Only what they typed counts, never what GAIA wrote about it: it may just have read a mail or a page.
"""

from typing import Final

from app.constants.hil import HIL_JUDGE_MAX_USER_TURNS
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import ConversationSource
from app.models.task_models import TaskDocument

#: Chats the user does not write in: GAIA's own work runs there, or another app does.
_THEY_DO_NOT_WRITE_IN: Final = frozenset(
    {
        ConversationSource.BACKGROUND,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.MCP,
    }
)


async def words_for_task(task: TaskDocument, said: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Return the task's title while it is theirs, else what they said before GAIA worded it; then what they said for this run."""
    asked_for = (
        (f"Task: {task.title.strip()}",)
        if task.worded_through_seq is None
        else await _said_in(
            task.source_conversation_id, task.user_id, through=task.worded_through_seq
        )
    )
    # What a run was parked with holds what the task was asked with too.
    return tuple(dict.fromkeys((*asked_for, *said)))


async def words_end_at(chat_id: str | None, user_id: str) -> int:
    """Return where what they typed for work made in a chat now ends, to be kept with that work."""
    return (
        0 if chat_id is None else await conversation_repository.log_head(chat_id, user_id=user_id)
    )


async def _said_in(chat_id: str | None, user_id: str, *, through: int) -> tuple[str, ...]:
    """Return the last few messages they sent in a chat up to an entry, whole; none in one they do not write in."""
    if chat_id is None:
        return ()
    source = await conversation_repository.get_source(chat_id, user_id=user_id)
    if source is None or source in _THEY_DO_NOT_WRITE_IN:
        return ()
    said = await conversation_repository.said_by_user(
        user_id, chat_id, through=through, limit=HIL_JUDGE_MAX_USER_TURNS
    )
    return tuple(text for each in said if (text := each.strip()))
