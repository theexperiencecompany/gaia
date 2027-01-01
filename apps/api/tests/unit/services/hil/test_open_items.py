"""What waits on the user in a chat, and the one way to answer each item: the AI's tool or a plain yes/no."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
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
    ApprovalDecision,
)
from app.constants.waits import QUESTION_TTL, WaitCondition, WaiterKind
from app.constants.workflows import CREATE_DRAFTED_WORKFLOW_TOOL
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import ApprovalRequested, Entry, Notice, Reply, UserMessage
from app.models.hil_models import ApprovalDescription, ApprovalLedgerDocument
from app.models.wait_models import WaitDocument
from app.services.conversation.ports import PlainReplyAnswer
from app.services.hil import open_items as open_items_module
from app.services.hil.answer_check import Justification, SaidTurn
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.ledger_decide import LedgerDecision
from app.services.hil.open_items import (
    Answered,
    AnswerOutcome,
    ItemAnswer,
    OpenItemKind,
    answer_open_item,
    answer_plain_reply,
    open_items,
)
from app.services.hil.pending import PendingApproval
from app.services.hil.prompts import INSTANT_DENY_FACT
from tests.factories import stable_object_id
from tests.helpers import last_await

MODULE = "app.services.hil.open_items"
QUESTIONS = "app.services.question_service"
USER = "6812f0b3c9a14e2b7d5a91cc"
CHAT = "tg-conv"
Q1 = stable_object_id("q1")
Q2 = stable_object_id("q2")


def _asked(approval_id: str) -> ApprovalRequested:
    return ApprovalRequested(
        id=f"approval:{approval_id}",
        task_id="t1",
        approval_id=approval_id,
        description=ApprovalDescription(action="Act", headline="Act", details=[]),
    )


def _said(text: str, *before: Entry) -> SaidTurn:
    """Return the user's message read for an answer, after what GAIA sent before it."""
    message = UserMessage(id="m9", text=text, surface=ConversationSource.TELEGRAM)
    return SaidTurn(message=message, before=before)


def _answer(
    words: str,
    decision: ApprovalDecision | None = None,
    change: str | None = None,
    *,
    sure: bool = True,
) -> ItemAnswer:
    """Answer the item GAIA sent last, in words the user wrote."""
    return ItemAnswer(
        why=Justification(user_words=words, anchor="follows"),
        sure=sure,
        decision=decision,
        change=change,
    )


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


def _question(wait_id: str = Q1, text: str = "Which calendar?") -> WaitDocument:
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
    addressed: AsyncMock
    asked: AsyncMock


@pytest.fixture
def seams() -> Iterator[Seams]:
    """Serve a Telegram chat with no question sent to it yet, both resolvers recording."""
    with (
        patch(f"{MODULE}.conversation_repository.get_source", _telegram_chat),
        patch(f"{QUESTIONS}.questions_sent_to", AsyncMock(return_value=[])) as sent,
        patch.object(
            approval_ledger_repository, "list_addressed", AsyncMock(return_value=[]), create=True
        ) as addressed,
        patch(f"{QUESTIONS}.questions_asked_in", AsyncMock(return_value=[])) as asked,
        patch(f"{MODULE}.decide_ledger", AsyncMock(side_effect=_committed)) as decide,
        patch(f"{QUESTIONS}.resume_with_answer", AsyncMock(return_value=True)) as resume,
    ):
        yield Seams(decide=decide, resume=resume, sent=sent, addressed=addressed, asked=asked)


async def _committed(approval_id: str, **_: object) -> LedgerDecision:
    return LedgerDecision(committed=True, approval_id=approval_id, outcome=None, action=None)


async def _telegram_chat(conversation_id: str, *, user_id: str) -> ConversationSource | None:
    return ConversationSource.TELEGRAM if (conversation_id, user_id) == (CHAT, USER) else None


TODO_CHAT = "todo-chat"


def _background_row(approval_id: str) -> ApprovalLedgerDocument:
    """Return an approval GAIA's own work asked in its todo's chat and sent to this bot chat."""
    return _row(approval_id).model_copy(
        update={
            "conversation_id": TODO_CHAT,
            "owner_run_type": "todo",
            "owner_id": "todo-1",
            "reply_to": f"telegram:{USER}",
        }
    )


def _waiting(
    *rows: ApprovalLedgerDocument, in_todo_chat: tuple[ApprovalLedgerDocument, ...] = ()
) -> AbstractContextManager[AsyncMock]:
    numbered = [PendingApproval(number=n, row=row) for n, row in enumerate(rows, start=1)]
    asked_elsewhere: dict[str, list[PendingApproval]] = {}
    for row in in_todo_chat:
        asked_elsewhere.setdefault(row.conversation_id, []).append(
            PendingApproval(number=1, row=row)
        )

    async def pending(conversation_id: str, user_id: str) -> list[PendingApproval]:
        if user_id != USER:
            return []
        return {CHAT: numbered, **asked_elsewhere}.get(conversation_id, [])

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
            (Q1, OpenItemKind.QUESTION, None, False),
        ]
        seams.sent.assert_awaited_once_with(USER, f"telegram:{USER}")

    @time_machine.travel(datetime(2026, 12, 10, 12, 0, tzinfo=UTC), tick=False)
    async def test_each_item_says_who_waits_on_it_and_when_it_lapses(self, seams: Seams) -> None:
        asked = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
        seams.sent.return_value = [_question()]
        background = _row("ap2").model_copy(
            update={"owner_run_type": "workflow", "owner_id": "wf-7", "created_at": asked}
        )
        with _waiting(_row("ap1"), background):
            items = await open_items(USER, CHAT)

        assert [(item.owner, item.summary) for item in items] == [
            ("this chat", "Email bob@x.com about Q3"),
            ("workflow:wf-7", "Email bob@x.com about Q3"),
            ("todo:todo-1", "Which calendar?"),
        ]
        assert items[1].created_at == asked
        assert items[1].expires_at == asked + timedelta(seconds=HIL_APPROVAL_TIMEOUT_SECONDS)
        question_asked = datetime(2026, 12, 10, 11, 57, tzinfo=UTC)
        assert items[2].created_at == question_asked
        assert items[2].expires_at == question_asked + QUESTION_TTL

    async def test_an_approval_background_work_sent_here_is_listed_without_a_number(
        self, seams: Seams
    ) -> None:
        """The bot chat answers it: its message carries no link, so a reply here must be able to decide it."""
        sent = _background_row("ap9")
        seams.addressed.return_value = [sent]
        with _waiting(_row("ap1"), in_todo_chat=(sent,)):
            items = await open_items(USER, CHAT)

        assert [(item.id, item.kind, item.number, item.owner) for item in items] == [
            ("ap1", OpenItemKind.APPROVAL, 1, "this chat"),
            ("ap9", OpenItemKind.APPROVAL, None, "todo:todo-1"),
        ]
        seams.addressed.assert_awaited_once_with(USER, f"telegram:{USER}")

    async def test_approvals_sent_here_from_different_chats_are_listed_oldest_first(
        self, seams: Seams
    ) -> None:
        newer = _background_row("ap8").model_copy(
            update={"conversation_id": "a-chat", "created_at": datetime.now(UTC)}
        )
        older = _background_row("ap9").model_copy(
            update={
                "conversation_id": "z-chat",
                "created_at": datetime.now(UTC) - timedelta(hours=1),
            }
        )
        seams.addressed.return_value = [newer, older]
        with _waiting(in_todo_chat=(newer, older)):
            items = await open_items(USER, CHAT)

        assert [item.id for item in items] == ["ap9", "ap8"]

    async def test_an_approval_sent_here_that_no_longer_waits_is_not_listed(
        self, seams: Seams
    ) -> None:
        seams.addressed.return_value = [_background_row("ap9")]
        with _waiting(_row("ap1")):
            items = await open_items(USER, CHAT)

        assert [item.id for item in items] == ["ap1"]

    async def test_a_plain_yes_in_the_bot_chat_approves_the_background_approval_sent_there(
        self, seams: Seams
    ) -> None:
        sent = _background_row("ap9")
        seams.addressed.return_value = [sent]
        with _waiting(in_todo_chat=(sent,)):
            answered = await answer_plain_reply(CHAT, USER, "yes")

        assert answered == PlainReplyAnswer(turn_fact=None)
        seams.decide.assert_awaited_once()
        assert last_await(seams.decide).args == ("ap9",)
        assert last_await(seams.decide).kwargs["kind"] == "approve"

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
    async def test_a_number_is_left_to_the_ai_while_a_batched_question_is_open(
        self, seams: Seams
    ) -> None:
        """A batched message numbers its questions too: "1 yes" may answer question 1, not approval 1."""
        seams.sent.return_value = [_question()]
        with _waiting(_row("ap1")):
            answered = await answer_plain_reply(CHAT, USER, "1 yes")

        assert answered is None
        seams.decide.assert_not_awaited()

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

    @pytest.mark.parametrize("message", ["yes but cc finance", "make it 9am", "hmm"])
    async def test_anything_but_plain_decisions_is_left_to_the_ai(
        self, seams: Seams, message: str
    ) -> None:
        with _waiting(_row("ap1")):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_not_awaited()

    async def test_a_numbered_no_never_approves_its_item(self, seams: Seams) -> None:
        """Regression: "1 yes 2 no" approved #2 once #1 had closed and the AI read the rest."""
        with _waiting(_row("ap1"), _row("ap2", "Set briefing schedule")):
            answer = await answer_plain_reply(CHAT, USER, "1 yes 2 no")

        assert [(c.args[0], c.kwargs["kind"]) for c in seams.decide.await_args_list] == [
            ("ap1", "approve"),
            ("ap2", "deny"),
        ]
        assert answer == PlainReplyAnswer(turn_fact=None)

    async def test_a_numbered_yes_leaves_the_items_it_does_not_name(self, seams: Seams) -> None:
        with _waiting(_row("ap1"), _row("ap2"), _row("ap3")):
            await answer_plain_reply(CHAT, USER, "yes 1 and 3")

        assert [c.args[0] for c in seams.decide.await_args_list] == ["ap1", "ap3"]

    @pytest.mark.regression
    @pytest.mark.parametrize("message", ["yes", "no", "yes to both", "no to all"])
    async def test_a_decision_naming_no_number_with_several_approvals_open_is_left_to_the_ai(
        self, seams: Seams, message: str
    ) -> None:
        """Regression: a yes after "yes but call it X" approved the superseded call beside its redo."""
        with _waiting(_row("ap1"), _row("ap2", "Set briefing schedule")):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_not_awaited()

    async def test_two_numbered_noes_tell_the_turn_each_it_declined(self, seams: Seams) -> None:
        with _waiting(_row("ap1"), _row("ap2", "Set briefing schedule")):
            answer = await answer_plain_reply(CHAT, USER, "1 no 2 no")

        assert answer == PlainReplyAnswer(
            turn_fact=INSTANT_DENY_FACT.format(
                summary="Email bob@x.com about Q3; Set briefing schedule"
            )
        )

    async def test_a_number_the_user_never_saw_decides_nothing(self, seams: Seams) -> None:
        with _waiting(_row("ap1"), _row("ap2")):
            assert await answer_plain_reply(CHAT, USER, "1 yes 3 no") is None

        seams.decide.assert_not_awaited()

    @pytest.mark.parametrize("message", ["create", "go ahead", "yes create it"])
    async def test_create_on_a_draft_approves_it_with_no_change(
        self, seams: Seams, message: str
    ) -> None:
        draft = _row("ap1", "Create the Standup workflow", tool=CREATE_DRAFTED_WORKFLOW_TOOL)
        with _waiting(draft):
            assert await answer_plain_reply(CHAT, USER, message) == PlainReplyAnswer(turn_fact=None)

        seams.decide.assert_awaited_once_with("ap1", user_id=USER, kind="approve", via="chat")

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

    @pytest.mark.parametrize("message", ["yes", "no", "what's up"])
    async def test_any_message_past_its_window_lapses_it(self, seams: Seams, message: str) -> None:
        with _waiting(self._consent(CONSENT_REPLY_WINDOW + timedelta(minutes=1))):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=CONSENT_LAPSED_FEEDBACK, via="chat"
        )

    @pytest.mark.parametrize(
        "message", ["yes, and stop asking for calendar too", "what's up", "1 yes but cc me"]
    )
    async def test_free_text_neither_approves_nor_lapses_it(
        self, seams: Seams, message: str
    ) -> None:
        """A forwarded or pasted "stop asking" never consents, and it does not close the question."""
        with _waiting(self._consent()):
            assert await answer_plain_reply(CHAT, USER, message) is None

        seams.decide.assert_not_awaited()

    async def test_a_numbered_plain_yes_approves_it_beside_other_items(self, seams: Seams) -> None:
        with _waiting(self._consent(), _row("ap1")):
            await answer_plain_reply(CHAT, USER, "1 yes 2 no")

        assert [(c.args[0], c.kwargs["kind"]) for c in seams.decide.await_args_list] == [
            ("ap9", "approve"),
            ("ap1", "deny"),
        ]

    async def test_the_ai_may_decline_it_but_never_approve_it(self, seams: Seams) -> None:
        with _waiting(self._consent()), pytest.raises(OpenItemRefusedError) as refused:
            await answer_open_item(
                USER, CHAT, "ap9", _answer("yes", "approve"), _said("yes", _asked("ap9"))
            )
        seams.decide.assert_not_awaited()
        assert str(refused.value) == (
            "This one changes what GAIA may do without asking, so only the user's own plain yes "
            "or the card approves it."
        )

        with _waiting(self._consent()):
            answered = await answer_open_item(
                USER, CHAT, "ap9", _answer("no", "deny"), _said("no", _asked("ap9"))
            )
            assert answered.outcome is AnswerOutcome.TAKEN
        seams.decide.assert_awaited_once_with(
            "ap9", user_id=USER, kind="deny", feedback=None, via="chat"
        )


class TestTheAiAnswer:
    async def test_each_approval_answer_goes_through_the_ledger_with_its_change(
        self, seams: Seams
    ) -> None:
        with _waiting(_row("ap1"), _row("ap2", "Create a todo")):
            await answer_open_item(
                USER,
                CHAT,
                "ap1",
                _answer("yes but cc finance", "approve", "cc finance"),
                _said("yes but cc finance", _asked("ap1")),
            )
            await answer_open_item(
                USER, CHAT, "ap2", _answer("no", "deny"), _said("no", _asked("ap2"))
            )

        assert [call.args[0] for call in seams.decide.await_args_list] == ["ap1", "ap2"]
        assert [call.kwargs["feedback"] for call in seams.decide.await_args_list] == [
            "cc finance",
            None,
        ]

    async def test_a_question_resumes_its_work_with_the_users_words(self, seams: Seams) -> None:
        question = _question()
        seams.sent.return_value = [question]
        with _waiting():
            answered = await answer_open_item(
                USER, CHAT, Q1, _answer("the work one"), _said("the work one", _notice())
            )

        assert answered.outcome is AnswerOutcome.TAKEN
        assert answered.summary == "Which calendar?"
        seams.resume.assert_awaited_once_with(
            question, "the work one", "reply", typed="the work one"
        )

    async def test_a_question_the_chats_own_work_asked_is_listed_once_and_left_for_its_dispatch(
        self, seams: Seams
    ) -> None:
        asked = _question().model_copy(
            update={
                "waiter": WaiterKind.CHAT,
                "waiter_id": CHAT,
                "subject_id": CHAT,
                "reply_to": "",
            }
        )
        seams.asked.return_value = [asked]
        seams.sent.return_value = [asked]
        with _waiting():
            listed = await open_items(USER, CHAT)
            answered = await answer_open_item(
                USER, CHAT, Q1, _answer("the work one"), _said("the work one", _notice())
            )

        assert [item.id for item in listed] == [Q1]
        assert (answered.outcome, answered.summary) == (
            AnswerOutcome.TAKEN_FOR_CHAT,
            "Which calendar?",
        )
        seams.resume.assert_not_awaited()
        seams.asked.assert_awaited_with(USER, CHAT)

    async def test_an_answer_to_another_chats_question_resumes_that_chat_not_this_one(
        self, seams: Seams
    ) -> None:
        """Regression: after /new, the answer ran as a new task here and left the asking chat's work paused."""
        asked = _chat_question(waiter_id="chat-a", subject_id="chat-a")
        seams.sent.return_value = [asked]
        with _waiting():
            answered = await answer_open_item(
                USER, CHAT, Q1, _answer("the work one"), _said("the work one", _notice())
            )

        assert answered.outcome is AnswerOutcome.TAKEN
        seams.resume.assert_awaited_once_with(asked, "the work one", "reply", typed="the work one")

    async def test_a_question_that_offered_choices_resumes_with_the_one_picked(
        self, seams: Seams
    ) -> None:
        question = _question().model_copy(update={"choices": ["Work", "Personal"]})
        seams.sent.return_value = [question]
        why = Justification(user_words="the work one", anchor="follows", choice="Work")
        with _waiting():
            await answer_open_item(
                USER, CHAT, Q1, ItemAnswer(why=why, sure=True), _said("the work one", _notice())
            )

        # "Work" is GAIA's word for it: only what they typed may let the run act unasked.
        seams.resume.assert_awaited_once_with(question, "Work", "reply", typed="the work one")

    async def test_reasons_that_do_not_hold_answer_nothing(self, seams: Seams) -> None:
        seams.sent.return_value = [_question()]
        with _waiting(), pytest.raises(OpenItemRefusedError, match="didn't write"):
            await answer_open_item(
                USER, CHAT, Q1, _answer("No answer provided"), _said("add Dune 3", _notice())
            )

        seams.resume.assert_not_awaited()

    async def test_not_sure_asks_even_when_the_reasons_would_not_hold(self, seams: Seams) -> None:
        """Review on #2278: an honest "unsure" with a word that offered no choice was refused instead of asked."""
        question = _question().model_copy(update={"choices": ["Work", "Personal"]})
        seams.sent.return_value = [question]
        why = Justification(user_words="maybe", anchor="named")
        with _waiting():
            answered = await answer_open_item(
                USER, CHAT, Q1, ItemAnswer(why=why, sure=False), _said("maybe", _notice())
            )

        assert answered == Answered(AnswerOutcome.UNSURE, "Which calendar?")
        seams.resume.assert_not_awaited()

    async def test_a_reason_that_does_not_hold_comes_back_as_its_check_worded_it(
        self, seams: Seams
    ) -> None:
        seams.sent.return_value = [_question()]
        why = Justification(user_words="the work one", anchor="reply_to")
        said = _said("the work one", _notice())
        with _waiting(), pytest.raises(OpenItemRefusedError) as refused:
            await answer_open_item(USER, CHAT, Q1, ItemAnswer(why=why, sure=True), said)

        assert str(refused.value) == (
            "That isn't recorded: their message isn't a reply to “Which calendar?”. Here follows "
            "holds: call answer_open_item again with anchor='follows' if their words answer it."
        )
        seams.resume.assert_not_awaited()

    @pytest.mark.regression
    async def test_a_late_yes_naming_a_drafts_title_decides_only_that_draft(
        self, seams: Seams
    ) -> None:
        """Regression: "Yes, create the Saturday run one" after other talk was refused, as a draft had no name."""
        run, errands = (
            _background_row(approval_id).model_copy(
                update={
                    "tool_name": CREATE_DRAFTED_WORKFLOW_TOOL,
                    "summary": f"Create the workflow “{title}”",
                    "args": {"title": title},
                }
            )
            for approval_id, title in (
                ("ap-run", "Saturday run"),
                ("ap-errands", "Saturday errands"),
            )
        )
        seams.addressed.return_value = [errands, run]
        why = Justification(user_words="Yes, create the Saturday run one", anchor="named")
        said = _said("Yes, create the Saturday run one", _notice())
        with _waiting(in_todo_chat=(errands, run)):
            answered = await answer_open_item(
                USER, CHAT, "ap-run", ItemAnswer(why=why, sure=True, decision="approve"), said
            )

        assert answered.outcome is AnswerOutcome.TAKEN
        seams.decide.assert_awaited_once_with(
            "ap-run", user_id=USER, kind="approve", feedback=None, via="chat"
        )

    async def test_a_reason_another_open_item_shares_answers_neither(self, seams: Seams) -> None:
        twin = _question(stable_object_id("q2"))
        seams.sent.return_value = [_question(), twin]
        why = Justification(user_words="the work one", anchor="follows")
        with _waiting(), pytest.raises(OpenItemRefusedError, match="more than one item"):
            await answer_open_item(
                USER, CHAT, Q1, ItemAnswer(why=why, sure=True), _said("the work one", _notice())
            )

        seams.resume.assert_not_awaited()

    async def test_a_request_marked_unsure_is_still_refused(self, seams: Seams) -> None:
        """A request is never a question to ask back: it is handled, and the item keeps waiting."""
        seams.sent.return_value = [_question()]
        why = Justification(user_words="add dune", anchor="follows", requests=("add dune",))
        with _waiting(), pytest.raises(OpenItemRefusedError, match="request you're acting on"):
            await answer_open_item(
                USER, CHAT, Q1, ItemAnswer(why=why, sure=False), _said("add dune", _notice())
            )

    async def test_a_question_with_no_choices_resumes_with_the_users_words(
        self, seams: Seams
    ) -> None:
        """Review on #2278: an unchecked choice replaced the quoted words on a question that offered none."""
        seams.sent.return_value = [_question()]
        why = Justification(user_words="the work one", anchor="follows", choice="personal")
        with _waiting():
            await answer_open_item(
                USER, CHAT, Q1, ItemAnswer(why=why, sure=True), _said("the work one", _notice())
            )

        assert last_await(seams.resume).args[1:] == ("the work one", "reply")

    async def test_not_sure_answers_nothing_and_says_which_item(self, seams: Seams) -> None:
        seams.sent.return_value = [_question()]
        with _waiting():
            answered = await answer_open_item(
                USER,
                CHAT,
                Q1,
                _answer("the work one", sure=False),
                _said("the work one", _notice()),
            )

        assert (answered.outcome, answered.summary) == (AnswerOutcome.UNSURE, "Which calendar?")
        seams.resume.assert_not_awaited()

    async def test_not_sure_about_a_count_asks_about_an_item_not_sent_last(
        self, seams: Seams
    ) -> None:
        why = Justification(user_words="maybe both", anchor="several")
        said = _said("maybe both", _asked("ap1"), _asked("ap2"))
        with _waiting(_row("ap1"), _row("ap2")):
            answered = await answer_open_item(
                USER, CHAT, "ap1", ItemAnswer(why=why, sure=False), said
            )

        assert answered.outcome is AnswerOutcome.UNSURE
        seams.decide.assert_not_awaited()

    @pytest.mark.regression
    async def test_not_sure_about_an_older_question_leaves_it_alone_instead_of_asking(
        self, seams: Seams
    ) -> None:
        """Regression: "yes" to a draft was met with "did you mean" an older question, three messages for one send."""
        seams.sent.return_value = [_question()]
        said = _said(
            "yes send it",
            _notice(),
            Reply(id="r9", reply_id="r9", attempt_id="a9", text="Here's the draft. Send it?"),
        )
        with _waiting(), pytest.raises(OpenItemRefusedError, match="isn't what they answered"):
            await answer_open_item(USER, CHAT, Q1, _answer("yes send it", sure=False), said)

        seams.resume.assert_not_awaited()

    async def test_a_question_answered_elsewhere_meanwhile_reports_nothing_changed(
        self, seams: Seams
    ) -> None:
        seams.sent.side_effect = [[_question()], []]
        answered_item = "Which calendar?"
        with _waiting():
            answered = await answer_open_item(
                USER, CHAT, Q1, _answer("the work one"), _said("the work one", _notice())
            )
            assert answered == Answered(AnswerOutcome.ALREADY, answered_item)

        seams.resume.assert_not_awaited()

    async def test_an_answer_that_came_second_reports_nothing_changed(self, seams: Seams) -> None:
        seams.decide.side_effect = None
        seams.decide.return_value = LedgerDecision(
            committed=False, approval_id="ap1", outcome=None, action=None
        )
        answered_item = "Email bob@x.com about Q3"
        with _waiting(_row("ap1")):
            answered = await answer_open_item(
                USER, CHAT, "ap1", _answer("yes", "approve"), _said("yes", _asked("ap1"))
            )
            assert answered == Answered(AnswerOutcome.ALREADY, answered_item)

    @pytest.mark.parametrize(
        ("item_id", "answer", "refusal"),
        [
            (
                "ap-elsewhere",
                _answer("yes", "approve"),
                "Nothing with id 'ap-elsewhere' is waiting in this chat.",
            ),
            (
                "ap1",
                _answer("yes"),
                "An approval is answered with a decision: approve or deny.",
            ),
        ],
        ids=["not-open-here", "approval-without-decision"],
    )
    async def test_an_answer_the_item_cannot_take_is_refused_for_the_ai_to_fix(
        self, seams: Seams, item_id: str, answer: ItemAnswer, refusal: str
    ) -> None:
        seams.sent.return_value = [_question()]
        with _waiting(_row("ap1")), pytest.raises(OpenItemRefusedError) as refused:
            await answer_open_item(USER, CHAT, item_id, answer, _said("yes", _asked("ap1")))

        assert str(refused.value) == refusal

        seams.decide.assert_not_awaited()
        seams.resume.assert_not_awaited()


def _notice() -> Notice:
    """Return the question as it reached the chat: the last thing GAIA sent."""
    return Notice(id="n1", text="Which calendar?", origin="question")


def _chat_question(**update: object) -> WaitDocument:
    return _question().model_copy(
        update={
            "waiter": WaiterKind.CHAT,
            "waiter_id": CHAT,
            "subject_id": CHAT,
            "reply_to": "",
            "about": "calendar",
            "choices": [],
            **update,
        }
    )


class TestAChatQuestionAnsweredByTheHandOff:
    async def _read(
        self,
        seams: Seams,
        said: SaidTurn,
        questions: list[WaitDocument],
        words: str = "yes, delete both",
        choice: str | None = None,
        requests: tuple[str, ...] = (),
    ) -> WaitDocument | None:
        seams.asked.return_value = questions
        with patch(f"{MODULE}.load_said_turn", AsyncMock(return_value=said)) as load, _waiting():
            found = await open_items_module.chat_question_answered(
                USER, CHAT, 9, words, choice, requests
            )
        load.assert_awaited_once_with(CHAT, USER, 9)
        seams.asked.assert_awaited_with(USER, CHAT)
        return found

    async def test_the_answer_closes_the_question_without_repeating_its_topic(
        self, seams: Seams
    ) -> None:
        """Kiran: a late "yes, delete both" never said "the two Kiran reminders"."""
        question = _chat_question(about="the two Kiran reminders")
        said = _said("yes, delete both", Notice(id="n0", text="Unrelated.", origin="question"))
        assert await self._read(seams, said, [question]) is question

    async def test_words_the_user_did_not_write_answer_nothing(self, seams: Seams) -> None:
        said = _said("add Dune 3 to my watchlist")
        assert await self._read(seams, said, [_chat_question()], "delete both") is None

    async def test_words_that_are_the_messages_request_answer_nothing(self, seams: Seams) -> None:
        """Review on #2330: a new request quoted as the answer closed the chat's free-form question."""
        said = _said("add Dune to my watchlist")
        words = "add Dune to my watchlist"
        assert await self._read(seams, said, [_chat_question()], words, None, (words,)) is None

    async def test_an_answer_beside_a_request_still_closes_the_question(self, seams: Seams) -> None:
        said = _said("yes, delete both and add Dune to my watchlist")
        found = await self._read(
            seams, said, [_chat_question()], "yes, delete both", None, ("add Dune to my watchlist",)
        )
        assert found is not None

    async def test_the_option_picked_names_which_of_two_questions_it_answers(
        self, seams: Seams
    ) -> None:
        first = _chat_question(choices=["Work", "Personal"])
        second = _chat_question(id=stable_object_id("q2"), choices=["Yes", "No"])
        said = _said("work please")
        assert await self._read(seams, said, [first, second], "work please", "Work") is first
        assert await self._read(seams, said, [first, second], "work please", "Maybe") is None

    async def test_two_open_questions_and_no_option_picked_answer_neither(
        self, seams: Seams
    ) -> None:
        second = _chat_question(id=stable_object_id("q2"))
        said = _said("yes, delete both")
        assert await self._read(seams, said, [_chat_question(), second]) is None

    async def test_a_question_a_background_run_sent_here_is_not_the_chats_to_close(
        self, seams: Seams
    ) -> None:
        said = _said("yes, delete both")
        assert await self._read(seams, said, [_question()]) is None

    async def test_a_message_sent_before_the_question_was_asked_answers_nothing(
        self, seams: Seams
    ) -> None:
        said = replace(_said("yes, delete both"), at=datetime.now(UTC) - timedelta(minutes=30))
        assert await self._read(seams, said, [_chat_question()]) is None

    async def test_a_picked_option_names_the_question_that_offered_it_not_a_free_form_one(
        self, seams: Seams
    ) -> None:
        picked = _chat_question().model_copy(update={"choices": ["Work", "Personal"]})
        free_form = _chat_question().model_copy(update={"id": Q2, "subject_name": "Which city?"})
        said = _said("the work one", Notice(id="n0", text="Unrelated.", origin="question"))

        assert await self._read(seams, said, [picked, free_form], "the work one", "Work") is picked

    async def test_a_question_another_conversation_sent_here_is_not_closed_by_a_handoff_here(
        self, seams: Seams
    ) -> None:
        """After /new, an older chat's question sent to this chat must resume in its own chat."""
        said = _said("yes, delete both", Notice(id="n0", text="Unrelated.", origin="question"))
        elsewhere = _chat_question(waiter_id="older-chat", subject_id="older-chat")

        assert await self._read(seams, said, [elsewhere]) is None

    async def test_with_no_user_message_at_that_seq_nothing_is_answered(self, seams: Seams) -> None:
        seams.asked.return_value = [_chat_question()]
        with patch(f"{MODULE}.load_said_turn", AsyncMock(return_value=None)):
            assert (
                await open_items_module.chat_question_answered(USER, CHAT, 9, "yes", None, ())
                is None
            )
