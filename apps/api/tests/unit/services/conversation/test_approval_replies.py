"""The approval reply port: an answer acknowledging what was decided, otherwise None, and a failing resolver propagates."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.hil import (
    HIL_ACK_APPROVED,
    HIL_ACK_DENIED,
    HIL_ACK_NOTHING_WAITING,
    HIL_ACKS_APPROVED_ONLY,
    HIL_ACKS_DENIED_ONLY,
    HIL_CLASSIFIER_HISTORY_TURNS,
)
from app.constants.waits import QUESTION_ANSWERED_ACK, WaitCondition, WaiterKind
from app.models.hil_models import ApprovalLedgerDocument, DecisionAction
from app.models.message_models import MessageDict
from app.models.wait_models import WaitDocument
from app.services.conversation.approval_replies import HilApprovalReplies
from app.services.conversation.ports import ApprovalAnswer
from app.services.hil.conversational import ApprovalReplyOutcome

_HISTORY: list[MessageDict] = [
    {"role": "user" if n % 2 == 0 else "assistant", "content": f"turn {n}"} for n in range(6)
]
_RESOLVE = "app.services.conversation.approval_replies.resolve_pending_from_message"


def _row(approval_id: str, tool_name: str) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument(
        approval_id=approval_id,
        conversation_id="c1",
        user_id="u1",
        fingerprint=f"fp-{approval_id}",
        tool_name=tool_name,
        args={"to": "bob@example.com"},
        created_at=datetime.now(UTC),
    )


_EMAIL = _row("ap1", "GMAIL_SEND_EMAIL")
_OTHER = _row("ap2", "NOTION_CREATE_PAGE")


@pytest.mark.parametrize(
    ("outcome", "ack"),
    [
        (ApprovalReplyOutcome("approve", (_EMAIL,), waiting=2), "Got it, I'll send an email."),
        (ApprovalReplyOutcome("deny", (_EMAIL,), waiting=2), "Understood, I won't send an email."),
        (ApprovalReplyOutcome("approve", (_EMAIL, _OTHER)), HIL_ACK_APPROVED),
        (ApprovalReplyOutcome("deny", (_EMAIL, _OTHER)), HIL_ACK_DENIED),
    ],
)
async def test_a_reply_that_decided_one_of_several_actions_is_acknowledged_by_name(
    outcome: ApprovalReplyOutcome, ack: str
) -> None:
    with patch(_RESOLVE, AsyncMock(return_value=outcome)) as resolve:
        answer = await HilApprovalReplies().resolve("c1", "u1", "yes", _HISTORY)

    assert answer == ApprovalAnswer(ack=ack)
    resolve.assert_awaited_once_with("c1", "u1", "yes", _HISTORY[-HIL_CLASSIFIER_HISTORY_TURNS:])


@pytest.mark.parametrize(
    ("action", "acks"), [("approve", HIL_ACKS_APPROVED_ONLY), ("deny", HIL_ACKS_DENIED_ONLY)]
)
async def test_a_reply_to_the_only_waiting_action_gets_a_short_ack(
    action: DecisionAction, acks: tuple[str, ...]
) -> None:
    outcome = ApprovalReplyOutcome(action, (_EMAIL,), waiting=1)

    with patch(_RESOLVE, AsyncMock(return_value=outcome)):
        answer = await HilApprovalReplies().resolve("c1", "u1", "sure", _HISTORY)

    assert answer is not None
    assert answer.ack in acks


@pytest.mark.parametrize("outcome", [ApprovalReplyOutcome("unrelated"), None])
async def test_a_reply_that_decided_nothing_is_no_answer(
    outcome: ApprovalReplyOutcome | None,
) -> None:
    with patch(_RESOLVE, AsyncMock(return_value=outcome)):
        assert await HilApprovalReplies().resolve("c1", "u1", "hi", _HISTORY) is None


async def test_a_bare_yes_with_nothing_waiting_is_told_so_plainly() -> None:
    with patch(_RESOLVE, AsyncMock(return_value=None)):
        answer = await HilApprovalReplies().resolve("c1", "u1", "yes", _HISTORY)

    assert answer == ApprovalAnswer(ack=HIL_ACK_NOTHING_WAITING)


async def test_a_yes_with_a_change_answers_with_no_words_of_its_own() -> None:
    """Run 4 bug 20: the work asks again with the change, and that ask is the reply."""
    amend = ApprovalReplyOutcome("approve", (_EMAIL,), amended=(_EMAIL,))

    with patch(_RESOLVE, AsyncMock(return_value=amend)):
        answer = await HilApprovalReplies().resolve("c1", "u1", "yes but cc sam", _HISTORY)

    assert answer == ApprovalAnswer(ack=None)


async def test_a_resolver_failure_propagates_instead_of_reading_as_no_decision() -> None:
    with (
        patch(_RESOLVE, AsyncMock(side_effect=RuntimeError("classifier down"))),
        pytest.raises(RuntimeError, match="classifier down"),
    ):
        await HilApprovalReplies().resolve("c1", "u1", "yes", [])


async def test_a_numbered_yes_with_nothing_waiting_is_no_answer() -> None:
    """A number names an approval: with none open it answers nothing, so the message runs as a request."""
    with patch(_RESOLVE, AsyncMock(return_value=None)):
        assert await HilApprovalReplies().resolve("c1", "u1", "yes 2", _HISTORY) is None


_ANSWER = "app.services.conversation.approval_replies.answer_from_bot_reply"
_ASKED = WaitDocument(
    id="60c5590f72eef292f9545afc",
    user_id="u1",
    condition=WaitCondition.QUESTION_ANSWERED,
    subject_id="todo-chat",
    subject_name="Which database?",
    waiter=WaiterKind.TODO,
    waiter_id="todo-1",
    created_at=datetime.now(UTC),
    number=1,
)


@pytest.mark.parametrize("outcome", [ApprovalReplyOutcome("unrelated"), None])
async def test_a_reply_that_decides_no_action_may_answer_a_question_sent_to_the_chat(
    outcome: ApprovalReplyOutcome | None,
) -> None:
    with (
        patch(_RESOLVE, AsyncMock(return_value=outcome)),
        patch(_ANSWER, AsyncMock(return_value=_ASKED)) as answered,
    ):
        answer = await HilApprovalReplies().resolve("c1", "u1", "the tasks one", _HISTORY)

    assert answer == ApprovalAnswer(ack=QUESTION_ANSWERED_ACK)
    answered.assert_awaited_once_with(
        "c1", "u1", "the tasks one", _HISTORY[-HIL_CLASSIFIER_HISTORY_TURNS:]
    )


async def test_a_reply_that_decided_an_action_answers_no_question() -> None:
    with (
        patch(_RESOLVE, AsyncMock(return_value=ApprovalReplyOutcome("approve", (_EMAIL,)))),
        patch(_ANSWER, AsyncMock(return_value=_ASKED)) as answered,
    ):
        await HilApprovalReplies().resolve("c1", "u1", "yes", _HISTORY)

    answered.assert_not_awaited()


@pytest.mark.parametrize("waiting", [True, False])
async def test_the_port_says_whether_a_question_waits_on_the_bot_chat(waiting: bool) -> None:
    with patch(
        "app.services.conversation.approval_replies.awaits_bot_answer",
        AsyncMock(return_value=waiting),
    ) as awaits:
        assert await HilApprovalReplies().awaits_answer("c1", "u1") is waiting

    awaits.assert_awaited_once_with("c1", "u1")


async def test_a_bare_yes_with_no_approval_waiting_answers_the_question_sent_to_the_chat() -> None:
    with (
        patch(_RESOLVE, AsyncMock(return_value=None)),
        patch(_ANSWER, AsyncMock(return_value=_ASKED)),
    ):
        answer = await HilApprovalReplies().resolve("c1", "u1", "yes", _HISTORY)

    assert answer == ApprovalAnswer(ack=QUESTION_ANSWERED_ACK)
