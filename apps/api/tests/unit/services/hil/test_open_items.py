"""What waits on the user in a chat, and the one way to answer each item: the AI's tool or a plain yes/no."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.chat import ConversationSource
from app.constants.hil import (
    CONSENT_LAPSED_FEEDBACK,
    CONSENT_REPLY_WINDOW,
    GRANT_STANDING_PERMISSION_TOOL,
    HIL_APPROVAL_TIMEOUT_SECONDS,
)
from app.constants.waits import QUESTION_TTL, WaitCondition, WaiterKind
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.models.hil_models import ApprovalLedgerDocument
from app.models.wait_models import WaitDocument
from app.services.conversation.ports import PlainReplyAnswer
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.ledger_decide import LedgerDecision
from app.services.hil.open_items import (
    ItemAnswer,
    OpenItemKind,
    answer_open_item,
    answer_plain_reply,
    open_items,
)
from app.services.hil.pending import PendingApproval
from app.services.hil.prompts import INSTANT_DENY_FACT

MODULE = "app.services.hil.open_items"
USER = "6812f0b3c9a14e2b7d5a91cc"
CHAT = "tg-conv"


def _row(
    approval_id: str,
    summary: str = "Email bob@x.com about Q3",
    tool: str = "GMAIL_SEND_EMAIL",
    age: timedelta = timedelta(minutes=1),
) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument(
        approval_id=approval_id,
        conversation_id=CHAT,
        user_id=USER,
        fingerprint=f"fp-{approval_id}",
        tool_name=tool,
        summary=summary,
        created_at=datetime.now(UTC) - age,
    )


def _question(wait_id: str = "q1", text: str = "Which calendar?") -> WaitDocument:
    return WaitDocument(
        id=wait_id,
        user_id=USER,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id="todo-chat",
        subject_name=text,
        waiter=WaiterKind.TODO,
        waiter_id="todo-1",
        created_at=datetime.now(UTC) - timedelta(minutes=3),
        reply_to=f"telegram:{USER}",
    )


@dataclass
class Seams:
    decide: AsyncMock
    resume: AsyncMock
    sent: AsyncMock


@pytest.fixture
def seams() -> Iterator[Seams]:
    """Serve a Telegram chat with no question sent to it yet, both resolvers recording."""
    with (
        patch(f"{MODULE}.conversation_repository.get_source", _telegram_chat),
        patch(f"{MODULE}.questions_sent_to", AsyncMock(return_value=[])) as sent,
        patch(f"{MODULE}.decide_ledger", AsyncMock(side_effect=_committed)) as decide,
        patch(f"{MODULE}.resume_with_answer", AsyncMock(return_value=True)) as resume,
    ):
        yield Seams(decide=decide, resume=resume, sent=sent)


async def _committed(approval_id: str, **_: object) -> LedgerDecision:
    return LedgerDecision(committed=True, approval_id=approval_id, outcome=None, action=None)


async def _telegram_chat(conversation_id: str, *, user_id: str) -> ConversationSource | None:
    return ConversationSource.TELEGRAM if (conversation_id, user_id) == (CHAT, USER) else None


def _waiting(*rows: ApprovalLedgerDocument) -> AbstractContextManager[AsyncMock]:
    numbered = [PendingApproval(number=n, row=row) for n, row in enumerate(rows, start=1)]

    async def pending(conversation_id: str, user_id: str) -> list[PendingApproval]:
        return numbered if (conversation_id, user_id) == (CHAT, USER) else []

    return patch(f"{MODULE}.pending_approvals", AsyncMock(side_effect=pending))


class TestTheList:
    async def test_approvals_keep_their_prompt_numbers_then_questions_sent_here_follow(
        self, seams: Seams
    ) -> None:
        seams.sent.return_value = [_question()]
        with _waiting(
            _row("ap1"),
            _row("ap2", "Create the Standup workflow", tool=CREATE_DRAFTED_WORKFLOW_TOOL),
            _row("ap3", "Stop asking before sending mail", tool=GRANT_STANDING_PERMISSION_TOOL),
        ):
            items = await open_items(USER, CHAT)

        assert [(item.id, item.kind, item.number, item.consent) for item in items] == [
            ("ap1", OpenItemKind.APPROVAL, 1, False),
            ("ap2", OpenItemKind.WORKFLOW_DRAFT, 2, False),
            ("ap3", OpenItemKind.APPROVAL, 3, True),
            ("q1", OpenItemKind.QUESTION, None, False),
        ]
        seams.sent.assert_awaited_once_with(USER, f"telegram:{USER}")

    @time_machine.travel(datetime(2026, 12, 10, 12, 0, tzinfo=UTC), tick=False)
    async def test_each_item_says_who_waits_on_it_and_when_it_lapses(self, seams: Seams) -> None:
        asked = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
        seams.sent.return_value = [_question()]
        background = _row("ap2").model_copy(
            update={"owner_run_type": "workflow", "owner_id": "wf-7", "created_at": asked}
        )
        undated = _row("ap3").model_copy(update={"created_at": None})
        with _waiting(_row("ap1"), background, undated):
            items = await open_items(USER, CHAT)

        assert [(item.owner, item.summary) for item in items] == [
            ("this chat", "Email bob@x.com about Q3"),
            ("workflow:wf-7", "Email bob@x.com about Q3"),
            ("this chat", "Email bob@x.com about Q3"),
            ("todo:todo-1", "Which calendar?"),
        ]
        assert items[1].created_at == asked
        assert items[1].expires_at == asked + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)
        assert items[2].expires_at is None
        question_asked = datetime(2026, 12, 10, 11, 57, tzinfo=UTC)
        assert items[3].created_at == question_asked
        assert items[3].expires_at == question_asked + QUESTION_TTL

    async def test_a_web_chat_lists_no_question_sent_elsewhere(self, seams: Seams) -> None:
        with (
            _waiting(_row("ap1")),
            patch(
                f"{MODULE}.conversation_repository.get_source",
                AsyncMock(return_value=ConversationSource.WEB),
            ),
        ):
            items = await open_items(USER, CHAT)

        assert [item.id for item in items] == ["ap1"]
        seams.sent.assert_not_awaited()


class TestAPlainReply:
    async def test_a_plain_yes_decides_the_one_approval_and_runs_no_turn(
        self, seams: Seams
    ) -> None:
        with _waiting(_row("ap1")):
            answer = await answer_plain_reply(CHAT, USER, "yes")

        seams.decide.assert_awaited_once_with("ap1", user_id=USER, kind="approve", via="chat")
        assert answer == PlainReplyAnswer(turn_fact=None)

    async def test_a_plain_no_decides_the_one_approval_and_tells_the_turn(
        self, seams: Seams
    ) -> None:
        with _waiting(_row("ap1")):
            answer = await answer_plain_reply(CHAT, USER, "No.")

        seams.decide.assert_awaited_once_with("ap1", user_id=USER, kind="deny", via="chat")
        assert answer == PlainReplyAnswer(
            turn_fact=INSTANT_DENY_FACT.format(summary="Email bob@x.com about Q3")
        )

    @pytest.mark.parametrize("message", ["yes do it", "yes but cc finance", "1 yes 2 no", "hmm"])
    async def test_anything_but_a_plain_yes_or_no_is_left_to_the_ai(
        self, seams: Seams, message: str
    ) -> None:
        with _waiting(_row("ap1")):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_not_awaited()

    async def test_a_yes_with_two_items_open_is_left_to_the_ai(self, seams: Seams) -> None:
        seams.sent.return_value = [_question()]
        with _waiting(_row("ap1")):
            assert await answer_plain_reply(CHAT, USER, "yes") is None

        seams.decide.assert_not_awaited()

    async def test_a_yes_to_a_lone_question_is_left_to_the_ai(self, seams: Seams) -> None:
        """A yes answers "send it?" but not "which calendar?": only the AI can tell."""
        seams.sent.return_value = [_question()]
        with _waiting():
            assert await answer_plain_reply(CHAT, USER, "yes") is None

        seams.resume.assert_not_awaited()

    async def test_a_yes_a_card_tap_beat_tells_the_turn_nothing(self, seams: Seams) -> None:
        seams.decide.side_effect = None
        seams.decide.return_value = LedgerDecision(
            committed=False, approval_id="ap1", outcome=None, action=None
        )
        with _waiting(_row("ap1")):
            assert await answer_plain_reply(CHAT, USER, "yes") is None


class TestASeparateTurnConsent:
    def _consent(self, age: timedelta = timedelta(minutes=1)) -> ApprovalLedgerDocument:
        return _row("ap9", "Stop asking before sending mail", GRANT_STANDING_PERMISSION_TOOL, age)

    async def test_a_fresh_plain_yes_while_it_waits_alone_approves_it(self, seams: Seams) -> None:
        with _waiting(self._consent()):
            assert await answer_plain_reply(CHAT, USER, "yes") is not None

        seams.decide.assert_awaited_once_with("ap9", user_id=USER, kind="approve", via="chat")

    @time_machine.travel(datetime(2026, 12, 10, 12, 0, tzinfo=UTC), tick=False)
    async def test_a_yes_on_the_last_moment_of_its_window_still_approves_it(
        self, seams: Seams
    ) -> None:
        with _waiting(self._consent(CONSENT_REPLY_WINDOW)):
            assert await answer_plain_reply(CHAT, USER, "yes") is not None

        seams.decide.assert_awaited_once_with("ap9", user_id=USER, kind="approve", via="chat")

    async def test_a_plain_no_declines_it_even_past_its_window(self, seams: Seams) -> None:
        with _waiting(self._consent(CONSENT_REPLY_WINDOW + timedelta(minutes=1))):
            assert await answer_plain_reply(CHAT, USER, "no") is not None

        seams.decide.assert_awaited_once_with("ap9", user_id=USER, kind="deny", via="chat")

    async def test_a_yes_past_its_window_lapses_it(self, seams: Seams) -> None:
        with _waiting(self._consent(CONSENT_REPLY_WINDOW + timedelta(minutes=1))):
            assert await answer_plain_reply(CHAT, USER, "yes") is None

        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=CONSENT_LAPSED_FEEDBACK, via="chat"
        )

    @pytest.mark.parametrize("message", ["yes, and stop asking for calendar too", "what's up"])
    async def test_any_other_message_lapses_it(self, seams: Seams, message: str) -> None:
        """A forwarded or pasted "stop asking" never consents."""
        with _waiting(self._consent()):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=CONSENT_LAPSED_FEEDBACK, via="chat"
        )

    async def test_a_yes_while_another_item_waits_lapses_it_and_decides_nothing_else(
        self, seams: Seams
    ) -> None:
        with _waiting(_row("ap1"), self._consent()):
            assert await answer_plain_reply(CHAT, USER, "yes") is None

        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=CONSENT_LAPSED_FEEDBACK, via="chat"
        )

    async def test_the_ai_may_decline_it_but_never_approve_it(self, seams: Seams) -> None:
        with _waiting(self._consent()), pytest.raises(OpenItemRefusedError) as refused:
            await answer_open_item(USER, CHAT, "ap9", ItemAnswer(decision="approve"))
        seams.decide.assert_not_awaited()
        assert str(refused.value) == (
            "This one changes what GAIA may do without asking, so only the user's own plain yes "
            "(sent while it is the only thing waiting) or the card approves it."
        )

        with _waiting(self._consent()):
            assert await answer_open_item(USER, CHAT, "ap9", ItemAnswer(decision="deny"))
        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=None, via="chat"
        )


class TestTheAiAnswer:
    async def test_each_approval_answer_goes_through_the_ledger_with_its_change(
        self, seams: Seams
    ) -> None:
        with _waiting(_row("ap1"), _row("ap2", "Create a todo")):
            await answer_open_item(USER, CHAT, "ap1", ItemAnswer("approve", "cc finance"))
            await answer_open_item(USER, CHAT, "ap2", ItemAnswer("deny"))

        assert [call.args[0] for call in seams.decide.await_args_list] == ["ap1", "ap2"]
        assert [call.kwargs["feedback"] for call in seams.decide.await_args_list] == [
            "cc finance",
            None,
        ]

    async def test_a_question_resumes_its_work_with_the_users_words(self, seams: Seams) -> None:
        question = _question()
        seams.sent.return_value = [question]
        with _waiting():
            assert await answer_open_item(USER, CHAT, "q1", ItemAnswer(text="the work one"))

        seams.resume.assert_awaited_once_with(question, "the work one", "reply")

    async def test_an_answer_that_came_second_reports_nothing_changed(self, seams: Seams) -> None:
        seams.decide.side_effect = None
        seams.decide.return_value = LedgerDecision(
            committed=False, approval_id="ap1", outcome=None, action=None
        )
        with _waiting(_row("ap1")):
            assert await answer_open_item(USER, CHAT, "ap1", ItemAnswer("approve")) is False

    @pytest.mark.parametrize(
        ("item_id", "answer", "refusal"),
        [
            (
                "ap-elsewhere",
                ItemAnswer("approve"),
                "Nothing with id 'ap-elsewhere' is waiting in this chat.",
            ),
            (
                "ap1",
                ItemAnswer(text="sure"),
                "An approval is answered with a decision: approve or deny.",
            ),
            ("q1", ItemAnswer("approve"), "A question is answered with the user's words, in text."),
        ],
        ids=["not-open-here", "approval-without-decision", "question-without-words"],
    )
    async def test_an_answer_the_item_cannot_take_is_refused_for_the_ai_to_fix(
        self, seams: Seams, item_id: str, answer: ItemAnswer, refusal: str
    ) -> None:
        seams.sent.return_value = [_question()]
        with _waiting(_row("ap1")), pytest.raises(OpenItemRefusedError) as refused:
            await answer_open_item(USER, CHAT, item_id, answer)

        assert str(refused.value) == refusal

        seams.decide.assert_not_awaited()
        seams.resume.assert_not_awaited()
