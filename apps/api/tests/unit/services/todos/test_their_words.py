"""Whose words a to-do's title is: the user's only when they were there to ask for it."""

from unittest.mock import AsyncMock, patch

import pytest

from app.models.chat_models import ConversationSource
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.wait_models import QuestionAnsweredPayload
from app.services.todos import their_words as module
from app.services.todos.their_words import their_words

pytestmark = pytest.mark.unit

ASKED = ("Tracked todo: Email the office for the key",)


async def _words(
    *,
    made_in: ConversationSource | None = None,
    about: ExternalRefSource | None = None,
    answered: QuestionAnsweredPayload | None = None,
    chat: str | None = "chat-1",
    title: str = " Email the office for the key ",
) -> tuple[str, ...]:
    async def _source(conversation_id: str, *, user_id: str) -> ConversationSource | None:
        return made_in if (conversation_id, user_id) == ("chat-1", "user-1") else None

    todo = TodoDocument(
        user_id="user-1",
        title=title,
        source_conversation_id=chat,
        external_ref=ExternalRef(source=about, id="ref-1") if about is not None else None,
    )
    with patch.object(module.conversation_repository, "get_source", AsyncMock(side_effect=_source)):
        return await their_words(todo, answered)


@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_title_counts_when_the_user_writes_in_the_chat_it_was_made_in(
    source: ConversationSource,
) -> None:
    not_theirs = {
        ConversationSource.BACKGROUND,
        ConversationSource.WORKFLOW_SYSTEM,
        ConversationSource.MCP,
    }
    assert await _words(made_in=source) == (() if source in not_theirs else ASKED)


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_a_title_nobody_can_place_does_not_count(chat: str | None) -> None:
    assert await _words(made_in=ConversationSource.WEB, chat=chat) == ()


async def test_a_blank_title_says_nothing() -> None:
    assert await _words(made_in=ConversationSource.WEB, title="  ") == ()


async def test_a_mail_names_its_todo_wherever_that_was_made() -> None:
    mail = ExternalRefSource.GMAIL_THREAD
    assert await _words(made_in=ConversationSource.WEB, about=mail) == ()


@pytest.mark.parametrize("about", [ExternalRefSource.INBOX_DESK, ExternalRefSource.APP_LEARNER])
async def test_the_todos_code_keeps_for_everyone_are_titled_by_code(
    about: ExternalRefSource,
) -> None:
    assert await _words(about=about, chat=None) == ASKED


async def test_an_answer_counts_only_in_the_users_own_words() -> None:
    def _said(in_their_words: bool) -> QuestionAnsweredPayload:
        return QuestionAnsweredPayload(
            conversation_id="todo-chat",
            question="Send it?",
            answer="Yes",
            in_their_words=in_their_words,
        )

    assert await _words(answered=_said(True)) == ("Yes",)
    assert await _words(answered=_said(False)) == ()
    assert await _words(made_in=ConversationSource.WEB, answered=_said(True)) == (*ASKED, "Yes")
