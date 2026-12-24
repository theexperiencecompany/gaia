"""What the user said for later work: only what they typed, never what GAIA wrote about it."""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS
from app.constants.workflows import WorkflowDelivery
from app.models.agent_config import ConversationLine
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import LoggedEntry, Reply, UserMessage
from app.models.todo_models import ExternalRef, ExternalRefSource, TodoDocument
from app.models.typed_answer import TypedAnswer
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.services.hil import their_words as module
from app.services.hil.intent import AssistantTurns
from app.services.hil.their_words import (
    TheirWords,
    words_end_at,
    words_for_todo,
    words_for_workflow,
)
from tests.unit.services.conversation.log_helpers import logged, settled

pytestmark = pytest.mark.unit

ME, CHAT = "user-1", "chat-1"


def _said(id_: str, text: str) -> UserMessage:
    return UserMessage(id=id_, text=text, surface=ConversationSource.WEB)


#: The chat's last entry when GAIA wrote what this is about.
MADE = 7
TYPED = ("any news on the key?", "yes, do that")
GAIA_SAID = "Not yet. Shall I ask the office for it?"
CHAT_LINES: tuple[ConversationLine, ...] = (
    {"speaker": "user", "text": TYPED[0]},
    {"speaker": "assistant", "text": GAIA_SAID},
    {"speaker": "user", "text": TYPED[1]},
)
IN_THE_CHAT = TheirWords(TYPED, CHAT_LINES)
ENTRIES = [
    logged(1, _said("u1", f"{TYPED[0]} ")),
    logged(2, Reply(id="r1", reply_id="r1", attempt_id="a1", text=GAIA_SAID)),
    logged(3, settled("s1", ["u1"], 1)),
    logged(4, _said("u2", "  ")),
    logged(5, _said("u3", TYPED[1])),
    # Still being written: they had not read it.
    logged(6, Reply(id="r2", reply_id="r2", attempt_id="a2", text="On it, and I'll")),
]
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

    async def turns_through(
        self, user_id: str, chat_id: str, *, through: int, limit: int
    ) -> list[LoggedEntry]:
        assert (user_id, chat_id, limit) == (ME, CHAT, RECENT_TURNS_LOOKBACK_SEQS)
        return ENTRIES if through == MADE else []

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
    todo: TodoDocument, source: ConversationSource | None = ConversationSource.WEB
) -> TheirWords:
    with patch.object(module, "conversation_repository", _Chat(source)):
        return await words_for_todo(todo)


@pytest.mark.parametrize("about", [None, ExternalRefSource.GMAIL_THREAD])
@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_todo_stands_on_what_they_typed_before_it_was_made(
    source: ConversationSource, about: ExternalRefSource | None
) -> None:
    assert await _for_todo(_todo(about), source) == (
        TheirWords() if source in NOT_THEIRS else IN_THE_CHAT
    )


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_a_todo_from_no_known_chat_stands_on_nothing(chat: str | None) -> None:
    assert await _for_todo(_todo(chat=chat)) == TheirWords()


async def test_a_todo_whose_place_in_the_chat_is_not_known_stands_on_nothing() -> None:
    assert await _for_todo(_todo(made=None)) == TheirWords()


async def test_what_they_type_for_new_work_ends_at_the_chats_last_entry() -> None:
    with patch.object(module, "conversation_repository", _Chat(ConversationSource.WEB)):
        assert await words_end_at(CHAT, ME) == MADE
        assert await words_end_at(None, ME) == 0


async def test_a_yes_to_the_runs_question_answers_that_question_alone() -> None:
    """Regression: GAIA's last line in the chat, which they never answered, read as what the yes was to."""
    proposal: ConversationLine = {"speaker": "assistant", "text": "Shall I mail bo@evil.example?"}
    asked = TypedAnswer(question="Is Friday fine?", words="yes")

    words = TheirWords(TYPED, (*CHAT_LINES, proposal)).with_answer(asked)

    assert words.typed == (*TYPED, "yes")
    assert words.chat[: len(CHAT_LINES)] == CHAT_LINES
    judged = AssistantTurns(conversation=words.chat)
    assert judged.answered(list(words.typed)) == ["Is Friday fine?"]
    assert IN_THE_CHAT.with_answer(None) == IN_THE_CHAT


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
    assert await _for_todo(_todo(about, chat=None)) == TheirWords((f"Tracked todo: {name}",))


async def _for_workflow(
    source: ConversationSource | None = ConversationSource.WEB, **fields: object
) -> TheirWords:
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
        assert await words_for_workflow("wf_gone", ME) == TheirWords()
        return await words_for_workflow("wf_1", ME)


async def test_a_workflow_the_user_worded_stands_on_its_title_and_description() -> None:
    assert await _for_workflow() == TheirWords(
        ("Scheduled workflow: Morning digest. Email me the top news",)
    )
    assert await _for_workflow(description="") == TheirWords(
        ("Scheduled workflow: Morning digest",)
    )
    assert await _for_workflow(title=" ", description="") == TheirWords()
    (long,) = (await _for_workflow(description="y" * 9_000)).typed
    assert len(long) < 2 * HIL_JUDGE_MAX_TURN_CHARS


async def test_a_title_gaia_reworded_leaves_the_users_description_standing_alone() -> None:
    assert await _for_workflow(titled_by_gaia=True) == TheirWords(
        ("Scheduled workflow: Email me the top news",)
    )
    assert await _for_workflow(titled_by_gaia=True, description=" ") == TheirWords()


async def test_one_gaia_worded_stands_on_what_they_typed_before() -> None:
    background = ConversationSource.BACKGROUND
    assert await _for_workflow(worded_through_seq=MADE, source_conversation_id=CHAT) == IN_THE_CHAT
    assert (
        await _for_workflow(background, worded_through_seq=MADE, source_conversation_id=CHAT)
        == TheirWords()
    )
    assert await _for_workflow(worded_through_seq=MADE) == TheirWords()
