"""What the user themselves said for work GAIA does later: the words that may let a call run unasked.

Only what they typed counts, never what GAIA wrote about it: it may just have read a mail or a page.
"""

from types import MappingProxyType
from typing import Final

from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS, HIL_JUDGE_MAX_USER_TURNS
from app.constants.todos import APP_LEARNER_TITLE, INBOX_DESK_TITLE
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.workflows import workflow_repository
from app.models.chat_models import ConversationSource
from app.models.todo_models import ExternalRefSource, TodoDocument
from app.models.wait_models import QuestionAnsweredPayload
from app.models.workflow_models import WorkflowDocument
from app.utils.general_utils import clip_text

#: Chats the user does not write in: GAIA's own work runs there, or another app does.
_THEY_DO_NOT_WRITE_IN: Final = frozenset(
    {
        ConversationSource.BACKGROUND,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.MCP,
    }
)
#: The to-dos GAIA keeps for everyone, by the name code gave them, whatever they are called since.
_NAMED_BY_CODE: Final = MappingProxyType(
    {
        ExternalRefSource.INBOX_DESK: INBOX_DESK_TITLE,
        ExternalRefSource.APP_LEARNER: APP_LEARNER_TITLE,
    }
)


async def words_for_todo(
    todo: TodoDocument, answered: QuestionAnsweredPayload | None = None
) -> tuple[str, ...]:
    """Return what they said before the to-do was made, then what they answered; empty when they said neither."""
    answers = (answered.answer,) if answered is not None and answered.in_their_words else ()
    if todo.external_ref is not None and (name := _NAMED_BY_CODE.get(todo.external_ref.source)):
        return (f"Tracked todo: {name}", *answers)
    typed = await _said_in(
        todo.source_conversation_id, todo.user_id, through=todo.worded_through_seq or 0
    )
    return (*typed, *answers)


async def words_for_workflow(workflow_id: str, user_id: str) -> tuple[str, ...]:
    """Return the workflow's title and description while they are the user's, else what they said before GAIA wrote them."""
    workflow = await workflow_repository.get_for_user(workflow_id, user_id)
    if workflow is None:
        return ()
    if workflow.worded_through_seq is None:
        return _title_and_description(workflow)
    return await _said_in(
        workflow.source_conversation_id, user_id, through=workflow.worded_through_seq
    )


def _title_and_description(workflow: WorkflowDocument) -> tuple[str, ...]:
    written = ". ".join(
        part for part in (workflow.title.strip(), workflow.description.strip()) if part
    )
    if not written:
        return ()
    return (clip_text(f"Scheduled workflow: {written}", HIL_JUDGE_MAX_TURN_CHARS),)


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
