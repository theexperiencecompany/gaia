"""What the user themselves said for work GAIA does later: the words that may let a call run unasked.

Only what they typed counts, never what GAIA wrote about it: it may just have read a mail or a page.
"""

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final, Self

from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS
from app.constants.todos import APP_LEARNER_TITLE, DAY_REVIEW_TITLE, INBOX_DESK_TITLE
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.workflows import workflow_repository
from app.helpers.agent_helpers import recent_conversation, recent_user_messages
from app.models.agent_config import ConversationLine
from app.models.chat_models import ConversationSource
from app.models.todo_models import ExternalRefSource, TodoDocument
from app.models.typed_answer import TypedAnswer
from app.models.workflow_models import WorkflowDocument
from app.services.conversation.turns_before import shown_turns
from app.utils.general_utils import clip_text

#: Chats the user does not write in: GAIA's own work runs there, or another app does.
THEY_DO_NOT_WRITE_IN: Final = frozenset(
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
        ExternalRefSource.DAY_REVIEW: DAY_REVIEW_TITLE,
    }
)


@dataclass(frozen=True)
class TheirWords:
    """What may let later work act unasked: what the user typed for it, and the chat they typed it in."""

    typed: tuple[str, ...] = ()
    #: That chat's last lines, both speakers', which say what a bare "yes, do that" answers.
    chat: tuple[ConversationLine, ...] = ()

    def with_answer(self, answered: TypedAnswer | None) -> Self:
        """Return these words with what they typed to the run's own question after them.

        Lines GAIA ended that chat on go: they never answered those there, and a bare "yes" to the
        run's question must not read as a yes to one of them.
        """
        if answered is None:
            return self
        lines = list(self.chat)
        while lines and _is_gaias(lines[-1]):
            lines.pop()
        return replace(
            self,
            typed=(*self.typed, answered.words),
            chat=(
                *lines,
                ConversationLine(speaker="assistant", text=answered.question),
                ConversationLine(speaker="user", text=answered.words),
            ),
        )


def _is_gaias(line: ConversationLine) -> bool:
    return line["speaker"] == "assistant"


async def words_for_todo(todo: TodoDocument) -> TheirWords:
    """Return what they typed before the to-do was made; read each time, so a chat they delete says nothing."""
    if todo.external_ref is not None and (name := _NAMED_BY_CODE.get(todo.external_ref.source)):
        return TheirWords((f"Tracked todo: {name}",))
    return await _said_in(
        todo.source_conversation_id, todo.user_id, through=todo.worded_through_seq
    )


async def words_for_workflow(workflow_id: str, user_id: str) -> TheirWords:
    """Return what the workflow says in the user's own words, else what they said before GAIA wrote it."""
    workflow = await workflow_repository.get_for_user(workflow_id, user_id)
    if workflow is None:
        return TheirWords()
    if workflow.worded_through_seq is None:
        return TheirWords(_as_they_wrote_it(workflow))
    return await _said_in(
        workflow.source_conversation_id, user_id, through=workflow.worded_through_seq
    )


def _as_they_wrote_it(workflow: WorkflowDocument) -> tuple[str, ...]:
    title = "" if workflow.titled_by_gaia else workflow.title.strip()
    written = ". ".join(part for part in (title, workflow.description.strip()) if part)
    if not written:
        return ()
    return (clip_text(f"Scheduled workflow: {written}", HIL_JUDGE_MAX_TURN_CHARS),)


async def words_end_at(chat_id: str | None, user_id: str) -> int:
    """Return where what they typed for work made in a chat now ends, to be kept with that work."""
    return (
        0 if chat_id is None else await conversation_repository.log_head(chat_id, user_id=user_id)
    )


async def _said_in(chat_id: str | None, user_id: str, *, through: int | None) -> TheirWords:
    """Return the last of a chat up to an entry, whole; nothing of one they do not write in."""
    if chat_id is None or through is None:
        return TheirWords()
    source = await conversation_repository.get_source(chat_id, user_id=user_id)
    if source is None or source in THEY_DO_NOT_WRITE_IN:
        return TheirWords()
    turns = shown_turns(
        await conversation_repository.turns_through(
            user_id, chat_id, through=through, limit=RECENT_TURNS_LOOKBACK_SEQS
        )
    )
    return TheirWords(tuple(recent_user_messages(turns, [])), tuple(recent_conversation(turns, [])))
