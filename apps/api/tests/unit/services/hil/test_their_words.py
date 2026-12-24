"""What the user said for later work: only what they typed, never what GAIA wrote about it."""

from unittest.mock import patch

import pytest

from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS, HIL_JUDGE_MAX_USER_TURNS
from app.constants.tasks import TASK_TITLE_MAX_CHARS, TaskAssignee
from app.models.chat_models import ConversationSource
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument
from app.services.hil import their_words as module
from app.services.hil.their_words import words_end_at, words_for_task

pytestmark = pytest.mark.unit

ME, CHAT = "user-1", "chat-1"
#: The chat's last entry when GAIA wrote what this is about.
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
        assert chat_id is not None
        return self._source if (chat_id, user_id) == (CHAT, ME) else None

    async def said_by_user(
        self, user_id: str, chat_id: str, *, through: int, limit: int
    ) -> list[str]:
        assert through is not None
        assert (user_id, chat_id, limit) == (ME, CHAT, HIL_JUDGE_MAX_USER_TURNS)
        return [f"{TYPED[0]} ", "  ", TYPED[1]] if through == MADE else []

    async def log_head(self, chat_id: str, *, user_id: str) -> int:
        return MADE if (chat_id, user_id) == (CHAT, ME) else 0


def _task(
    about: ExternalRefSource | None = None,
    chat: str | None = CHAT,
    made: int | None = MADE,
    title: str = "Email office@harbour.example",
) -> TaskDocument:
    return TaskDocument(
        id="task-1",
        user_id=ME,
        assignee=TaskAssignee.GAIA,
        title=title,
        source_conversation_id=chat,
        external_ref_source=about,
        external_ref_id=None if about is None else "ref-1",
        worded_through_seq=made,
    )


async def _for_task(
    task: TaskDocument, source: ConversationSource | None = ConversationSource.WEB
) -> tuple[str, ...]:
    with patch.object(module, "conversation_repository", _Chat(source)):
        return await words_for_task(task)


@pytest.mark.parametrize("about", [None, ExternalRefSource.GMAIL_THREAD])
@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_task_gaia_worded_stands_on_what_they_typed_before_it_was_made(
    source: ConversationSource, about: ExternalRefSource | None
) -> None:
    assert await _for_task(_task(about), source) == (() if source in NOT_THEIRS else TYPED)


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_a_task_gaia_worded_in_no_known_chat_stands_on_nothing(chat: str | None) -> None:
    assert await _for_task(_task(chat=chat)) == ()


@pytest.mark.parametrize("chat", [None, CHAT])
async def test_a_title_of_theirs_stands_for_itself(chat: str | None) -> None:
    assert await _for_task(_task(chat=chat, made=None)) == ("Task: Email office@harbour.example",)


async def test_a_long_title_is_cut_to_what_the_judge_reads() -> None:
    (said,) = await _for_task(_task(made=None, title="é" * TASK_TITLE_MAX_CHARS))
    assert len(said) <= HIL_JUDGE_MAX_TURN_CHARS


async def test_what_they_type_for_new_work_ends_at_the_chats_last_entry() -> None:
    with patch.object(module, "conversation_repository", _Chat(ConversationSource.WEB)):
        assert await words_end_at(CHAT, ME) == MADE
        assert await words_end_at(None, ME) == 0


@pytest.mark.parametrize(
    ("about", "name"),
    [
        (ExternalRefSource.INBOX_DESK, "Inbox desk"),
        (ExternalRefSource.APP_LEARNER, "Learn from your connected apps"),
    ],
)
async def test_a_task_code_keeps_goes_by_the_name_code_gave_it(
    about: ExternalRefSource, name: str
) -> None:
    assert await _for_task(_task(about, chat=None)) == (f"Task: {name}",)
