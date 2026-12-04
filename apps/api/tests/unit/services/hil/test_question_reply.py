"""Only a real answer counts: a message answers GAIA's open question only when the reply classifier reads it so."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.chat import ConversationSource
from app.constants.hil import ReplyChoice
from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW, WaitCondition, WaiterKind
from app.models.jev_models import JevReplyVerdict
from app.models.message_models import MessageDict
from app.models.wait_models import WaitDocument
from app.services.hil.question_reply import (
    answer_from_bot_reply,
    answer_in_chat,
    answers_question,
    awaits_bot_answer,
    confirms_irreversible,
)

MODULE = "app.services.hil.question_reply"
USER = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
DM = f"telegram:{USER}"
HISTORY: list[MessageDict] = [{"role": "assistant", "content": "Which database?"}]


def _question(
    number: int = 1, todo_id: str = "todo-1", text: str = "Which database?"
) -> WaitDocument:
    return WaitDocument(
        id=f"q{number}",
        user_id=USER,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=f"chat-{todo_id}",
        subject_name=text,
        waiter=WaiterKind.TODO,
        waiter_id=todo_id,
        created_at=NOW - timedelta(minutes=5),
        number=number,
        reply_to=DM,
    )


def _reads(choice: ReplyChoice, confidence: float = 0.95) -> AsyncMock:
    """Stand in for the JEV reply classifier, the one model call, reading the reply one way."""
    verdict = JevReplyVerdict(choice=choice, confidence=confidence, probabilities={})
    return AsyncMock(return_value=([verdict], 10, 2))


class TestAnswersQuestion:
    async def test_a_plain_yes_or_no_is_an_answer_with_no_model(self) -> None:
        with patch(f"{MODULE}.ask_jev_reply", AsyncMock()) as classifier:
            assert await answers_question("yes", "Ship it?") is True
            assert await answers_question("No.", "Ship it?") is True

        classifier.assert_not_awaited()

    async def test_a_yes_that_names_more_is_no_plain_answer_and_goes_to_the_classifier(
        self,
    ) -> None:
        with patch(f"{MODULE}.ask_jev_reply", _reads(ReplyChoice.UNRELATED)) as classifier:
            assert await answers_question("yes 2", "Ship it?") is False

        classifier.assert_awaited_once()

    async def test_the_classifier_reads_the_reply_after_the_turns_it_follows(self) -> None:
        history: list[MessageDict] = [{"role": "assistant", "content": "Which database?"}]
        with patch(f"{MODULE}.ask_jev_reply", _reads(ReplyChoice.AMEND)) as classifier:
            await answers_question("the tasks one", "Which database?", history)
            await answers_question("the tasks one", "Which database?")

        assert [c.args[2] for c in classifier.await_args_list] == [history, []]

    @pytest.mark.parametrize(
        ("choice", "answers"),
        [
            (ReplyChoice.APPROVE, True),
            (ReplyChoice.AMEND, True),
            (ReplyChoice.DENY, True),
            (ReplyChoice.UNRELATED, False),
            (ReplyChoice.LEAVE, False),
        ],
    )
    async def test_the_classifier_decides_whether_a_free_reply_answers(
        self, choice: ReplyChoice, answers: bool
    ) -> None:
        with patch(f"{MODULE}.ask_jev_reply", _reads(choice)) as classifier:
            assert await answers_question("the tasks one", "Which database?") is answers

        message, actions, _history = classifier.await_args.args
        assert (message, actions) == (
            "the tasks one",
            {1: "Answer GAIA's question: Which database?"},
        )

    async def test_an_unsure_reading_is_no_answer(self) -> None:
        with patch(f"{MODULE}.ask_jev_reply", _reads(ReplyChoice.AMEND, confidence=0.1)):
            assert await answers_question("hmm the tasks one maybe", "Which database?") is False

    async def test_a_classifier_failure_propagates_instead_of_reading_as_no_answer(self) -> None:
        with (
            patch(f"{MODULE}.ask_jev_reply", AsyncMock(side_effect=RuntimeError("jev down"))),
            pytest.raises(RuntimeError, match="jev down"),
        ):
            await answers_question("the tasks one", "Which database?")


class TestInChat:
    async def test_an_unrelated_message_is_a_new_request_and_the_question_stays_open(self) -> None:
        """Every dispatch used to answer the open question, whatever the user said."""
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=_question())),
            patch(f"{MODULE}.ask_jev_reply", _reads(ReplyChoice.UNRELATED)),
            patch(f"{MODULE}.close_question", AsyncMock(return_value=True)) as closed,
        ):
            answered = await answer_in_chat(USER, "chat-todo-1", "what's the weather tomorrow?")

        assert answered is None
        closed.assert_not_awaited()

    async def test_a_real_answer_closes_the_question(self) -> None:
        asked = _question()
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=asked)) as opened,
            patch(f"{MODULE}.ask_jev_reply", _reads(ReplyChoice.AMEND)) as classifier,
            patch(f"{MODULE}.close_question", AsyncMock(return_value=True)) as closed,
        ):
            answered = await answer_in_chat(USER, "chat-todo-1", "the tasks one")

        assert answered is asked
        assert classifier.await_args.args[1] == {1: "Answer GAIA's question: Which database?"}
        opened.assert_awaited_once_with(USER, "chat-todo-1")
        closed.assert_awaited_once_with(asked, "reply")

    async def test_with_no_question_open_nothing_is_read(self) -> None:
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=None)),
            patch(f"{MODULE}.ask_jev_reply", AsyncMock()) as classifier,
        ):
            assert await answer_in_chat(USER, "chat", "the tasks one") is None

        classifier.assert_not_awaited()


class TestInTheBotChatItWasSentTo:
    @pytest.fixture(autouse=True)
    def source(self) -> Iterator[AsyncMock]:
        with patch(
            f"{MODULE}.conversation_repository.get_source",
            AsyncMock(return_value=ConversationSource.TELEGRAM),
        ) as source:
            yield source

    async def _reply(
        self, message: str, sent: list[WaitDocument], reads: ReplyChoice = ReplyChoice.AMEND
    ) -> tuple[WaitDocument | None, AsyncMock, AsyncMock]:
        with (
            patch(f"{MODULE}.questions_sent_to", AsyncMock(return_value=sent)) as found,
            patch(f"{MODULE}.ask_jev_reply", _reads(reads)) as classifier,
            patch(f"{MODULE}.resume_with_answer", AsyncMock(return_value=True)) as resumed,
        ):
            answered = await answer_from_bot_reply("tg-conv", USER, message, HISTORY)
        found.assert_awaited_once_with(USER, DM)
        return answered, resumed, classifier

    async def test_a_numbered_reply_answers_that_one_of_several_and_resumes_its_run(self) -> None:
        first, second = _question(1, "todo-1"), _question(2, "todo-2", "Which calendar?")

        answered, resumed, _ = await self._reply("2: the work one", [first, second])

        assert answered is second
        resumed.assert_awaited_once_with(second, "the work one", "reply")

    async def test_a_bare_reply_answers_the_one_question_open(self, source: AsyncMock) -> None:
        only = _question()

        answered, resumed, classifier = await self._reply("the tasks one", [only])

        assert answered is only
        resumed.assert_awaited_once_with(only, "the tasks one", "reply")
        classifier.assert_awaited_once_with(
            "the tasks one", {1: "Answer GAIA's question: Which database?"}, HISTORY
        )
        source.assert_awaited_once_with("tg-conv", user_id=USER)

    async def test_a_bare_reply_answers_nothing_while_several_are_open(self) -> None:
        answered, resumed, _ = await self._reply(
            "the tasks one", [_question(1, "todo-1"), _question(2, "todo-2")]
        )

        assert answered is None
        resumed.assert_not_awaited()

    async def test_a_bare_reply_that_is_a_new_request_answers_nothing(self) -> None:
        answered, resumed, _ = await self._reply(
            "remind me to call mom", [_question()], reads=ReplyChoice.UNRELATED
        )

        assert answered is None
        resumed.assert_not_awaited()

    async def test_a_number_no_open_question_holds_is_read_as_a_bare_reply(self) -> None:
        only = _question(1)

        answered, resumed, _ = await self._reply("3 pm works", [only])

        assert answered is only
        resumed.assert_awaited_once_with(only, "3 pm works", "reply")

    async def test_the_chat_says_whether_a_question_waits_on_it(self, source: AsyncMock) -> None:
        with patch(f"{MODULE}.questions_sent_to", AsyncMock(return_value=[_question()])) as found:
            assert await awaits_bot_answer("tg-conv", USER) is True
        with patch(f"{MODULE}.questions_sent_to", AsyncMock(return_value=[])):
            assert await awaits_bot_answer("tg-conv", USER) is False

        found.assert_awaited_once_with(USER, DM)
        source.assert_awaited_with("tg-conv", user_id=USER)


async def test_a_web_chat_is_no_bot_chat_and_answers_nothing_sent_elsewhere() -> None:
    with (
        patch(
            f"{MODULE}.conversation_repository.get_source",
            AsyncMock(return_value=ConversationSource.WEB),
        ),
        patch(f"{MODULE}.questions_sent_to", AsyncMock()) as found,
    ):
        assert await answer_from_bot_reply("web-conv", USER, "1 yes", []) is None
        assert await awaits_bot_answer("web-conv", USER) is False

    found.assert_not_awaited()


class TestAnIrreversibleConfirmation:
    def test_a_fresh_standalone_yes_confirms_up_to_the_end_of_the_window(self) -> None:
        assert confirms_irreversible(_question(), "yes", NOW) is True
        last = _question().created_at + IRREVERSIBLE_CONFIRM_WINDOW
        assert confirms_irreversible(_question(), "yes", last) is True

    @pytest.mark.parametrize(
        ("message", "at"),
        [
            ("yes", NOW + IRREVERSIBLE_CONFIRM_WINDOW),
            ("yes, and the archive too", NOW),
            ("yes 2", NOW),
            ("no", NOW),
        ],
        ids=["late", "not-standalone", "names-another", "a-no"],
    )
    def test_anything_else_is_refused(self, message: str, at: datetime) -> None:
        """The old gate honoured any dispatch within an hour; the yes must be plain and fresh."""
        assert confirms_irreversible(_question(), message, at) is False
