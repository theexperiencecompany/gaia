"""Only a real answer counts: a message answers GAIA's open question only when the reply classifier reads it so."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.chat import ConversationSource
from app.constants.hil import HIL_JEV_ANSWER_LINE, HIL_JEV_ANSWER_QUESTION_KEY
from app.constants.waits import IRREVERSIBLE_CONFIRM_WINDOW, WaitCondition, WaiterKind
from app.models.jev_models import JevDecisionsResponse, JevNoulAnswer
from app.models.message_models import MessageDict
from app.models.wait_models import WaitDocument
from app.services.hil.question_reply import (
    answer_from_bot_reply,
    answers_question,
    awaits_bot_answer,
    confirms_irreversible,
    question_answered_in_chat,
)
from tests.factories import stable_object_id

MODULE = "app.services.hil.question_reply"
USER = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
DM = f"telegram:{USER}"
HISTORY: list[MessageDict] = [{"role": "assistant", "content": "Which database?"}]


def _question(
    number: int = 1, todo_id: str = "todo-1", text: str = "Which database?"
) -> WaitDocument:
    return WaitDocument(
        id=stable_object_id(f"q{number}"),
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


ANSWERS, NO_ANSWER = 0.95, 0.03


def _reads(probability: float) -> AsyncMock:
    """Stand in for JEV, the one model call, giving P(the reply answers the question)."""
    body = JevDecisionsResponse(
        answers={HIL_JEV_ANSWER_QUESTION_KEY: JevNoulAnswer(type="noul", noul=probability)}
    )
    return AsyncMock(return_value=body)


def _asked(classifier: AsyncMock) -> dict[str, object]:
    """Return the Decisions state the one JEV call was sent."""
    state, _questions = classifier.await_args.args
    return state


class TestAnswersQuestion:
    async def test_a_bare_yes_to_a_pick_one_question_is_no_answer(self) -> None:
        """Live Telegram: "yes" to "which Wayanad todo?" closed the question, so it was asked twice."""
        with patch(f"{MODULE}.post_decisions", _reads(NO_ANSWER)) as classifier:
            assert await answers_question("yes", "Which trip: Ooty or Munnar?") is False

        assert _asked(classifier) == {"question": "Which trip: Ooty or Munnar?", "reply": "yes"}

    @pytest.mark.parametrize(
        ("probability", "answers"),
        [
            (HIL_JEV_ANSWER_LINE, True),
            (ANSWERS, True),
            (HIL_JEV_ANSWER_LINE - 0.01, False),
            (NO_ANSWER, False),
        ],
    )
    async def test_jev_decides_against_the_line(self, probability: float, answers: bool) -> None:
        with patch(f"{MODULE}.post_decisions", _reads(probability)):
            assert await answers_question("the tasks one", "Which database?") is answers

    async def test_jev_reads_the_reply_after_the_turns_it_follows(self) -> None:
        with patch(f"{MODULE}.post_decisions", _reads(ANSWERS)) as classifier:
            await answers_question("the tasks one", "Which database?", HISTORY)

        assert _asked(classifier)["recent_conversation"] == HISTORY

    async def test_a_jev_failure_propagates_instead_of_reading_as_no_answer(self) -> None:
        with (
            patch(f"{MODULE}.post_decisions", AsyncMock(side_effect=RuntimeError("jev down"))),
            pytest.raises(RuntimeError, match="jev down"),
        ):
            await answers_question("the tasks one", "Which database?")

    async def test_an_answer_with_no_probability_raises(self) -> None:
        with (
            patch(
                f"{MODULE}.post_decisions", AsyncMock(return_value=JevDecisionsResponse(answers={}))
            ),
            pytest.raises(ValueError, match="no JEV noul answer"),
        ):
            await answers_question("the tasks one", "Which database?")


class TestInChat:
    async def test_an_unrelated_message_is_a_new_request_and_the_question_stays_open(self) -> None:
        """Every dispatch used to answer the open question, whatever the user said."""
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=_question())),
            patch(f"{MODULE}.post_decisions", _reads(NO_ANSWER)),
        ):
            answered = await question_answered_in_chat(
                USER, "chat-todo-1", "what's the weather tomorrow?"
            )

        assert answered is None

    async def test_a_real_answer_names_the_question_it_answers(self) -> None:
        asked = _question()
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=asked)) as opened,
            patch(f"{MODULE}.post_decisions", _reads(ANSWERS)) as classifier,
        ):
            answered = await question_answered_in_chat(USER, "chat-todo-1", "the tasks one")

        assert answered is asked
        assert _asked(classifier)["question"] == "Which database?"
        opened.assert_awaited_once_with(USER, "chat-todo-1")

    async def test_with_no_question_open_nothing_is_read(self) -> None:
        with (
            patch(f"{MODULE}.open_question_in", AsyncMock(return_value=None)),
            patch(f"{MODULE}.post_decisions", AsyncMock()) as classifier,
        ):
            assert await question_answered_in_chat(USER, "chat", "the tasks one") is None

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
        self, message: str, sent: list[WaitDocument], reads: float = ANSWERS
    ) -> tuple[WaitDocument | None, AsyncMock, AsyncMock]:
        with (
            patch(f"{MODULE}.questions_sent_to", AsyncMock(return_value=sent)) as found,
            patch(f"{MODULE}.post_decisions", _reads(reads)) as classifier,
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
        classifier.assert_awaited_once()
        assert _asked(classifier) == {
            "question": "Which database?",
            "reply": "the tasks one",
            "recent_conversation": HISTORY,
        }
        source.assert_awaited_once_with("tg-conv", user_id=USER)

    async def test_a_bare_reply_answers_nothing_while_several_are_open(self) -> None:
        answered, resumed, _ = await self._reply(
            "the tasks one", [_question(1, "todo-1"), _question(2, "todo-2")]
        )

        assert answered is None
        resumed.assert_not_awaited()

    async def test_a_bare_reply_that_is_a_new_request_answers_nothing(self) -> None:
        answered, resumed, _ = await self._reply(
            "remind me to call mom", [_question()], reads=NO_ANSWER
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
