"""What the user themselves said for work GAIA does later: the words that may let a call run unasked.

Only what they typed counts, never what GAIA wrote about it: it may just have read a mail or a page.
"""

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final, NamedTuple, Self

from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS
from app.constants.task_work import APP_LEARNER_TITLE, INBOX_DESK_TITLE
from app.db.repositories.conversations import conversation_repository
from app.helpers.agent_helpers import recent_conversation, recent_user_messages
from app.models.agent_config import ConversationLine
from app.models.chat_models import ConversationSource
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument
from app.models.typed_answer import TypedAnswer
from app.services.conversation.turns_before import shown_turns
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


class ByGaia(NamedTuple):
    """An edit GAIA made for the user, and the chat it was working in."""

    conversation_id: str | None


async def words_for_task(task: TaskDocument) -> TheirWords:
    """Return the task's title while it is the user's, else the one they gave it and what they typed before GAIA renamed it.

    What they typed is read each time, so a chat they delete says nothing.
    """
    source = task.external_ref_source
    if source is not None and (name := _NAMED_BY_CODE.get(source)):
        return TheirWords((_named(name),))
    if task.worded_through_seq is None:
        return TheirWords((_named(task.title),))
    said = await _said_in(
        task.source_conversation_id, task.user_id, through=task.worded_through_seq
    )
    if task.title_they_wrote is None:
        return said
    return TheirWords((_named(task.title_they_wrote), *said.typed), said.chat)


def _named(title: str) -> str:
    return clip_text(f"Task: {title.strip()}", HIL_JUDGE_MAX_TURN_CHARS)


async def words_end_at(chat_id: str | None, user_id: str) -> int:
    """Return where what they typed for work made in a chat now ends, to be kept with that work."""
    return (
        0 if chat_id is None else await conversation_repository.log_head(chat_id, user_id=user_id)
    )


async def words_once_reworded(
    task: TaskDocument, by_gaia: ByGaia, *, is_new_work: bool
) -> tuple[str | None, int]:
    """Return the chat, and the place in it, where their words for a task end once GAIA retitles or reopens it.

    In the chat where they asked for that. GAIA doing so on its own leaves what the task stood on,
    but what they typed for finished work lets nothing of the new work run unasked.
    """
    chat_id = by_gaia.conversation_id
    if chat_id is not None and await _they_write_in(chat_id, task.user_id):
        return chat_id, await words_end_at(chat_id, task.user_id)
    stood_on = 0 if is_new_work else task.worded_through_seq or 0
    return task.source_conversation_id, stood_on


async def _they_write_in(chat_id: str, user_id: str) -> bool:
    source = await conversation_repository.get_source(chat_id, user_id=user_id)
    return source is not None and source not in _THEY_DO_NOT_WRITE_IN


async def _said_in(chat_id: str | None, user_id: str, *, through: int) -> TheirWords:
    """Return the last of a chat up to an entry, whole; nothing of one they do not write in."""
    if chat_id is None or not await _they_write_in(chat_id, user_id):
        return TheirWords()
    turns = shown_turns(
        await conversation_repository.turns_through(
            user_id, chat_id, through=through, limit=RECENT_TURNS_LOOKBACK_SEQS
        )
    )
    return TheirWords(tuple(recent_user_messages(turns, [])), tuple(recent_conversation(turns, [])))
