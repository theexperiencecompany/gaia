"""What the user themselves said for a to-do's run: the words that may let a call run unasked."""

from typing import Final

from app.db.repositories.conversations import conversation_repository
from app.models.chat_models import ConversationSource
from app.models.todo_models import ExternalRefSource, TodoDocument
from app.models.wait_models import QuestionAnsweredPayload

#: Chats the user does not write in: GAIA's own work runs there, or another app does.
_THEY_DO_NOT_WRITE_IN: Final = frozenset(
    {
        ConversationSource.BACKGROUND,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.MCP,
    }
)


async def their_words(
    todo: TodoDocument, answered: QuestionAnsweredPayload | None = None
) -> tuple[str, ...]:
    """Return the to-do as they asked for it, then what they answered; empty when they said neither."""
    title = todo.title.strip()
    asked_for = (f"Tracked todo: {title}",) if title and await _asked_for(todo) else ()
    answers = (answered.answer,) if answered is not None and answered.in_their_words else ()
    return asked_for + answers


async def _asked_for(todo: TodoDocument) -> bool:
    """Whether its title puts a request of theirs, and not what GAIA read in a mail or an app."""
    if todo.external_ref is not None:
        # Code titles the to-dos GAIA keeps for everyone; a mail thread's is named after the mail.
        return todo.external_ref.source is not ExternalRefSource.GMAIL_THREAD
    if todo.source_conversation_id is None:
        return False
    source = await conversation_repository.get_source(
        todo.source_conversation_id, user_id=todo.user_id
    )
    return source is not None and source not in _THEY_DO_NOT_WRITE_IN
