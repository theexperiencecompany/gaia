"""What the user said for later work: only what they typed, never what GAIA wrote about it."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS, HIL_JUDGE_MAX_USER_TURNS
from app.constants.workflows import WorkflowDelivery
from app.models.chat_models import ConversationSource
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.wait_models import QuestionAnsweredPayload
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.services.hil import their_words as module
from app.services.hil.their_words import words_end_at, words_for_todo, words_for_workflow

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
        return self._source if (chat_id, user_id) == (CHAT, ME) else None

    async def said_by_user(
        self, user_id: str, chat_id: str, *, through: int, limit: int
    ) -> list[str]:
        assert (user_id, chat_id, limit) == (ME, CHAT, HIL_JUDGE_MAX_USER_TURNS)
        return [f"{TYPED[0]} ", "  ", TYPED[1]] if through == MADE else []

    async def log_head(self, chat_id: str, *, user_id: str) -> int:
        return MADE if (chat_id, user_id) == (CHAT, ME) else 0


def _todo(
    about: ExternalRefSource | None = None, chat: str | None = CHAT, made: int | None = MADE
) -> TodoDocument:
    return TodoDocument(
        user_id=ME,
        title="Email office@harbour.example",
        source_conversation_id=chat,
        external_ref=ExternalRef(source=about, id="ref-1") if about is not None else None,
        worded_through_seq=made,
    )


async def _for_todo(
    todo: TodoDocument,
    source: ConversationSource | None = ConversationSource.WEB,
    answered: QuestionAnsweredPayload | None = None,
) -> tuple[str, ...]:
    with patch.object(module, "conversation_repository", _Chat(source)):
        return await words_for_todo(todo, answered)


@pytest.mark.parametrize("about", [None, ExternalRefSource.GMAIL_THREAD])
@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_todo_stands_on_what_they_typed_before_it_was_made(
    source: ConversationSource, about: ExternalRefSource | None
) -> None:
    assert await _for_todo(_todo(about), source) == (() if source in NOT_THEIRS else TYPED)


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_a_todo_from_no_known_chat_stands_on_nothing(chat: str | None) -> None:
    assert await _for_todo(_todo(chat=chat)) == ()


async def test_a_todo_whose_place_in_the_chat_is_not_known_stands_on_nothing() -> None:
    assert await _for_todo(_todo(made=None)) == ()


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
async def test_a_todo_code_keeps_goes_by_the_name_code_gave_it(
    about: ExternalRefSource, name: str
) -> None:
    assert await _for_todo(_todo(about, chat=None)) == (f"Tracked todo: {name}",)


async def test_an_answer_counts_only_in_their_own_words() -> None:
    def _said(in_their_words: bool) -> QuestionAnsweredPayload:
        return QuestionAnsweredPayload(
            conversation_id="c", question="Send it?", answer="Yes", in_their_words=in_their_words
        )

    nowhere, desk = _todo(chat=None), _todo(ExternalRefSource.INBOX_DESK)
    assert await _for_todo(nowhere, answered=_said(True)) == ("Yes",)
    assert await _for_todo(nowhere, answered=_said(False)) == ()
    assert await _for_todo(_todo(), answered=_said(True)) == (*TYPED, "Yes")
    assert await _for_todo(desk, answered=_said(True)) == ("Tracked todo: Inbox desk", "Yes")


async def _for_workflow(
    source: ConversationSource | None = ConversationSource.WEB, **fields: object
) -> tuple[str, ...]:
    workflow = WorkflowDocument.model_validate(
        {
            "id": "wf_1",
            "user_id": ME,
            "title": " Morning digest ",
            "description": "Email me the top news ",
            "prompt": "p",
            "steps": [],
            "trigger_config": TriggerConfig(type=TriggerType.MANUAL),
            "delivery": WorkflowDelivery.NOW,
            **fields,
        }
    )

    async def _get(workflow_id: str, user_id: str) -> WorkflowDocument | None:
        return workflow if (workflow_id, user_id) == ("wf_1", ME) else None

    with (
        patch.object(module, "conversation_repository", _Chat(source)),
        patch.object(module.workflow_repository, "get_for_user", AsyncMock(side_effect=_get)),
    ):
        assert await words_for_workflow("wf_gone", ME) == ()
        return await words_for_workflow("wf_1", ME)


async def test_a_workflow_the_user_worded_stands_on_its_title_and_description() -> None:
    assert await _for_workflow() == ("Scheduled workflow: Morning digest. Email me the top news",)
    assert await _for_workflow(description="") == ("Scheduled workflow: Morning digest",)
    assert await _for_workflow(title=" ", description="") == ()
    (long,) = await _for_workflow(description="y" * 9_000)
    assert len(long) < 2 * HIL_JUDGE_MAX_TURN_CHARS


async def test_one_gaia_worded_stands_on_what_they_typed_before() -> None:
    background = ConversationSource.BACKGROUND
    assert await _for_workflow(worded_through_seq=MADE, source_conversation_id=CHAT) == TYPED
    assert (
        await _for_workflow(background, worded_through_seq=MADE, source_conversation_id=CHAT) == ()
    )
    assert await _for_workflow(worded_through_seq=MADE) == ()
