"""What the user said for later work: only what they typed, never what GAIA wrote about it."""

from unittest.mock import patch

import pytest

from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.hil import HIL_JUDGE_MAX_TURN_CHARS
from app.constants.tasks import TASK_TITLE_MAX_CHARS, TaskAssignee
from app.models.agent_config import ConversationLine
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import LoggedEntry, Reply, UserMessage
from app.models.external_ref_models import ExternalRefSource
from app.models.task_models import TaskDocument
from app.models.typed_answer import TypedAnswer
from app.services.hil import their_words as module
from app.services.hil.intent import AssistantTurns
from app.services.hil.their_words import TheirWords, words_end_at, words_for_task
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


def _task(
    about: ExternalRefSource | None = None,
    chat: str | None = CHAT,
    made: int | None = MADE,
    title: str = "Email office@harbour.example",
    was_named: str | None = None,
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
        title_they_wrote=was_named,
    )


async def _for_task(
    task: TaskDocument, source: ConversationSource | None = ConversationSource.WEB
) -> TheirWords:
    with patch.object(module, "conversation_repository", _Chat(source)):
        return await words_for_task(task)


@pytest.mark.parametrize("about", [None, ExternalRefSource.GMAIL_THREAD])
@pytest.mark.parametrize("source", list(ConversationSource))
async def test_a_task_gaia_worded_stands_on_what_they_typed_before_it_was_made(
    source: ConversationSource, about: ExternalRefSource | None
) -> None:
    assert await _for_task(_task(about), source) == (
        TheirWords() if source in NOT_THEIRS else IN_THE_CHAT
    )


@pytest.mark.parametrize("chat", [None, "chat-gone"])
async def test_a_task_gaia_worded_in_no_known_chat_stands_on_nothing(chat: str | None) -> None:
    assert await _for_task(_task(chat=chat)) == TheirWords()


@pytest.mark.parametrize("chat", [None, CHAT])
async def test_a_title_of_theirs_stands_for_itself(chat: str | None) -> None:
    assert await _for_task(_task(chat=chat, made=None)) == TheirWords(
        ("Task: Email office@harbour.example",)
    )


async def test_a_title_gaia_reworded_leaves_the_one_they_wrote_standing_beside_what_they_typed() -> (
    None
):
    """Regression: "rename it" in a chat dropped their own words, and the task asked every week."""
    renamed = _task(title="Mail everyone", was_named=" Email the office ")
    assert await _for_task(renamed) == TheirWords(("Task: Email the office", *TYPED), CHAT_LINES)
    assert await _for_task(renamed, ConversationSource.BACKGROUND) == TheirWords(
        ("Task: Email the office",)
    )


async def test_a_long_title_is_cut_to_what_the_judge_reads() -> None:
    (said,) = (await _for_task(_task(made=None, title="é" * TASK_TITLE_MAX_CHARS))).typed
    assert len(said) <= HIL_JUDGE_MAX_TURN_CHARS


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
async def test_a_task_code_keeps_goes_by_the_name_code_gave_it(
    about: ExternalRefSource, name: str
) -> None:
    assert await _for_task(_task(about, chat=None)) == TheirWords((f"Task: {name}",))
