"""What the user said for a task's run: only what they typed, never what GAIA wrote about it."""

from unittest.mock import patch

import pytest

from app.constants.hil import HIL_JUDGE_MAX_USER_TURNS
from app.constants.tasks import TaskAssignee
from app.models.chat_models import ConversationSource
from app.models.task_models import TaskDocument
from app.services.hil import their_words as module
from app.services.hil.their_words import words_end_at, words_for_task

pytestmark = pytest.mark.unit

ME, CHAT = "user-1", "chat-1"
#: The chat's last entry when GAIA made the task.
MADE = 7
TYPED = ("any news on the key?", "ask the office for it")
#: Chats GAIA works in by itself, and those another app opens.
NOT_THEIRS = {
    ConversationSource.BACKGROUND,
    ConversationSource.WORKFLOW_SYSTEM,
    ConversationSource.MCP,
}


class _Chat:
    """One chat of the user's, and what they typed in it up to entry MADE."""

    def __init__(self, source: ConversationSource | None) -> None:
        self._source = source

    async def get_source(self, chat_id: str, *, user_id: str) -> ConversationSource | None:
        return self._source if (chat_id, user_id) == (CHAT, ME) else None

    async def said_by_user(
        self, user_id: str, chat_id: str, *, through: int, limit: int
    ) -> list[str]:
        assert (user_id, chat_id, limit) == (ME, CHAT, HIL_JUDGE_MAX_USER_TURNS)
        return [f"{TYPED[0]} ", "  ", TYPED[1]] if through == MADE else []

    async def log_head(self, chat_id: str, *, user_id: str) -> int:
        return MADE if (chat_id, user_id) == (CHAT, ME) else 0


async def _words(
    *,
    made: int | None = MADE,
    source: ConversationSource | None = ConversationSource.WEB,
    chat: str | None = CHAT,
    said: tuple[str, ...] = (),
) -> tuple[str, ...]:
    task = TaskDocument(
        id="6a86d47d4d42eebf6a5670b3",
        user_id=ME,
        assignee=TaskAssignee.GAIA,
        title=" Email office@harbour.example ",
        source_conversation_id=chat,
        worded_through_seq=made,
    )
    with patch.object(module, "conversation_repository", _Chat(source)):
        return await words_for_task(task, said)


@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_task_gaia_worded_stands_on_what_they_typed_before_it_was_made(
    source: ConversationSource,
) -> None:
    assert await _words(source=source) == (() if source in NOT_THEIRS else TYPED)


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_one_from_no_known_chat_stands_on_nothing(chat: str | None) -> None:
    assert await _words(chat=chat) == ()


async def test_one_the_user_worded_stands_on_its_title() -> None:
    assert await _words(made=None) == ("Task: Email office@harbour.example",)
    assert await _words(made=None, chat=None) == ("Task: Email office@harbour.example",)


async def test_what_they_said_for_the_run_comes_after_what_they_asked_for() -> None:
    assert await _words(said=("Yes",)) == (*TYPED, "Yes")
    assert await _words(chat=None, said=("Yes",)) == ("Yes",)
    # Resumed after an approval, it brings what the task was asked with along.
    assert await _words(said=(*TYPED, "Yes")) == (*TYPED, "Yes")


async def test_what_they_type_for_new_work_ends_at_the_chats_last_entry() -> None:
    with patch.object(module, "conversation_repository", _Chat(ConversationSource.WEB)):
        assert await words_end_at(CHAT, ME) == MADE
        assert await words_end_at(None, ME) == 0
