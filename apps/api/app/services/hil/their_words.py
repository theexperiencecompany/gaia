"""What the user themselves said for work GAIA does later: the words that may let a call run unasked.

Only what they typed counts, never what GAIA wrote about it: it may just have read a mail or a page.
"""

from types import MappingProxyType
from typing import Final, NamedTuple

from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS, HIL_JUDGE_MAX_USER_TURNS
from app.constants.task_work import APP_LEARNER_TITLE, INBOX_DESK_TITLE
from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import ConversationSource
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument
from app.utils.general_utils import clip_text

#: Chats the user does not write in: GAIA's own work runs there, or another app does.
_THEY_DO_NOT_WRITE_IN: Final = frozenset(
    {
        ConversationSource.BACKGROUND,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.MCP,
    }
)
#: The tasks GAIA keeps for everyone, by the name code gave them, whatever they are called since.
_NAMED_BY_CODE: Final = MappingProxyType(
    {
        ExternalRefSource.INBOX_DESK: INBOX_DESK_TITLE,
        ExternalRefSource.APP_LEARNER: APP_LEARNER_TITLE,
    }
)


class ByGaia(NamedTuple):
    """An edit GAIA made for the user, and the chat it was working in."""

    conversation_id: str | None


async def words_for_task(task: TaskDocument) -> tuple[str, ...]:
    """Return the task's title while it is the user's, else what they typed before GAIA wrote it.

    What they typed is read each time, so a chat they delete says nothing.
    """
    source = task.external_ref_source
    if source is not None and (name := _NAMED_BY_CODE.get(source)):
        return (f"Task: {name}",)
    if task.worded_through_seq is None:
        return (clip_text(f"Task: {task.title.strip()}", HIL_JUDGE_MAX_TURN_CHARS),)
    return await _said_in(
        task.source_conversation_id, task.user_id, through=task.worded_through_seq
    )


async def words_end_at(chat_id: str | None, user_id: str) -> int:
    """Return where what they typed for work made in a chat now ends, to be kept with that work."""
    return (
        0 if chat_id is None else await conversation_repository.log_head(chat_id, user_id=user_id)
    )


async def words_once_reworded(task: TaskDocument, by_gaia: ByGaia) -> tuple[str | None, int]:
    """Return the chat, and the place in it, where their words for a task end once GAIA retitles it.

    In the chat where they asked for that; GAIA doing so on its own leaves what the task stood on.
    """
    chat_id = by_gaia.conversation_id
    if chat_id is not None and await _they_write_in(chat_id, task.user_id):
        return chat_id, await words_end_at(chat_id, task.user_id)
    return task.source_conversation_id, task.worded_through_seq or 0


async def _they_write_in(chat_id: str, user_id: str) -> bool:
    source = await conversation_repository.get_source(chat_id, user_id=user_id)
    return source is not None and source not in _THEY_DO_NOT_WRITE_IN


async def _said_in(chat_id: str | None, user_id: str, *, through: int) -> tuple[str, ...]:
    """Return the last few messages they sent in a chat up to an entry, whole; none in one they do not write in."""
    if chat_id is None or not await _they_write_in(chat_id, user_id):
        return ()
    said = await conversation_repository.said_by_user(
        user_id, chat_id, through=through, limit=HIL_JUDGE_MAX_USER_TURNS
    )
    return tuple(text for each in said if (text := each.strip()))
