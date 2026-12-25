"""Sending what the user said yes to: whose, through which account, and what is said when it can't be."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace
from app.constants.hil import GMAIL_SEND_DRAFT_TOOL
from app.constants.mail_threads import GMAIL_UPDATE_DRAFT_TOOL
from app.constants.tasks import SEND_HOLD
from app.models.execute_models import AllowedEffect, DispatchError, DispatchErrorKind, Exposure
from app.models.external_ref_models import ExternalRefSource
from app.models.mail_thread_models import MailThread, SavedDraft
from app.models.outbox_models import Owed, TaskDraftSend
from app.models.task_ask_models import AskDraft, KeptAsk, KeptAskUpdate
from app.services.tasks.jobs.mail_thread import sending
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.utils.errors import AppError
from shared.py.analytics.catalog.tasks import TaskAskAnswered, TaskAskPutOff
from tests.helpers import last_await
from tests.unit.services.tasks.jobs.test_mail_thread_rules import _look

pytestmark = pytest.mark.unit

TASK = _look().task.model_copy(
    update={
        "external_ref_source": ExternalRefSource.GMAIL_THREAD,
        "external_ref_id": "t1",
        "external_ref_account": "ca_2",
    }
)
ME, ID = TASK.user_id, TASK.id
NOW = datetime(2027, 1, 6, 10, tzinfo=UTC)
AT = NOW + timedelta(seconds=8)
MAIL = AskDraft(to_name="Dana W", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")
SAVED = SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m1", draft_thread_id="t9")
THREAD = MailThread(last_message_id="m1", draft=SAVED)
OWED = TaskDraftSend(user_id=ME, task_id=ID, send_at=AT)
SENT = ToolExecutionResult(ok=True, resolved_name="x", output={"id": "m2"})


def _ask(**fields: object) -> KeptAsk:
    said = {"user_id": ME, "task_id": ID, "happened": "Dana wrote.", "question": "Say yes?"}
    return KeptAsk.model_validate({**said, "draft": MAIL, **fields})


@pytest.fixture(autouse=True)
def tasks() -> Iterator[MagicMock]:
    with patch.object(sending, "task_repository") as tasks:
        tasks.get = tasks.lock = AsyncMock(return_value=TASK)
        tasks.mail_thread = AsyncMock(return_value=THREAD)
        tasks.keep_mail_thread, tasks.update = AsyncMock(), AsyncMock()
        yield tasks


@pytest.fixture(autouse=True)
def asks() -> Iterator[MagicMock]:
    with patch.object(sending, "task_ask_repository") as asks:
        asks.get = AsyncMock(return_value=_ask(send_at=AT))
        asks.hold_to_send = AsyncMock(
            side_effect=lambda ask, draft, wait: _ask(draft=draft, send_at=AT)
        )
        asks.take_back = AsyncMock(return_value=True)
        asks.update, asks.delete = AsyncMock(return_value=_ask()), AsyncMock()
        yield asks


@pytest.fixture(autouse=True)
def shown() -> Iterator[MagicMock]:
    """Collect whose open pages are told that something changed."""
    with patch.object(sending, "state_changed") as shown:
        yield shown


@pytest.fixture(autouse=True)
def counted() -> Iterator[MagicMock]:
    with patch.object(sending, "count") as counted:
        yield counted


def _standing(standing: DraftStanding | None) -> AsyncMock:
    return AsyncMock(return_value=standing)


@pytest.mark.parametrize(
    ("words", "body", "is_reworded"),
    [(None, "Yes", False), (" Yes ", "Yes", False), (" On Friday. ", "On Friday.", True)],
)
async def test_a_yes_owes_that_mail_in_a_moment_for_its_owner(
    asks: MagicMock,
    shown: MagicMock,
    counted: MagicMock,
    words: str | None,
    body: str,
    is_reworded: bool,
) -> None:
    with (
        patch.object(sending, "_standing_of", _standing(DraftStanding.OURS)),
        patch.object(sending.outbox_repository, "add", AsyncMock()) as add,
    ):
        await sending.say_yes(ME, ID, words)
    add.assert_awaited_once_with(
        [Owed(payload=OWED, key=f"{ID}:{AT.isoformat()}", wait=SEND_HOLD)], user_id=ME
    )
    held = last_await(asks.hold_to_send).args[1]
    assert (held.body, held.is_reworded) == (body, is_reworded)
    # Read once to check it, and again under the lock.
    assert asks.get.await_args_list == [call(ID, user_id=ME)] * 2
    counted.assert_called_once_with(ME, TaskAskAnswered(is_reworded=is_reworded))
    shown.assert_called_once_with(ME)


@pytest.mark.parametrize(
    ("task", "ask"),
    [
        (None, _ask()),
        (TASK.model_copy(update={"completed_at": NOW}), _ask()),
        (TASK, None),
        (TASK, _ask(draft=None)),
    ],
    ids=["deleted", "done", "nothing asked", "only a question"],
)
async def test_there_is_nothing_to_say_yes_to(
    tasks: MagicMock, asks: MagicMock, task: object, ask: KeptAsk | None
) -> None:
    tasks.lock = AsyncMock(return_value=task)
    asks.get.return_value = ask
    with (
        patch.object(sending, "_standing_of", _standing(DraftStanding.OURS)),
        pytest.raises(AppError, match="isn't waiting for an answer"),
    ):
        await sending.say_yes(ME, ID, None)
    asks.hold_to_send.assert_not_awaited()


async def test_a_task_nobody_has_is_named_in_the_error(tasks: MagicMock) -> None:
    tasks.get = AsyncMock(return_value=None)
    with pytest.raises(AppError) as refused:
        await sending.say_yes(ME, ID, None)
    assert (refused.value.status_code, refused.value.meta["task_id"]) == (404, ID)
    tasks.get.assert_awaited_once_with(ID, user_id=ME)


async def test_taking_back_and_putting_off_show_on_that_users_pages(
    asks: MagicMock, shown: MagicMock, counted: MagicMock
) -> None:
    await sending.take_back(ME, ID)
    await sending.put_off(ME, ID, "Asia/Kolkata", NOW)
    assert [call.args for call in shown.call_args_list] == [(ME,), (ME,)]
    counted.assert_called_once_with(ME, TaskAskPutOff())
    put_off = last_await(asks.update)
    assert (put_off.args, put_off.kwargs["user_id"]) == ((ID,), ME)
    assert put_off.kwargs["update"].remind_at == datetime(2027, 1, 7, 2, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("task", "ask"),
    [(None, _ask(send_at=AT)), (TASK, None), (TASK, _ask(draft=None)), (TASK, _ask(send_at=NOW))],
    ids=["its task is gone", "its ask is gone", "no mail any more", "another yes"],
)
async def test_a_yes_that_no_longer_stands_sends_nothing(
    tasks: MagicMock, asks: MagicMock, task: object, ask: KeptAsk | None
) -> None:
    tasks.get = AsyncMock(return_value=task)
    asks.get.return_value = ask
    with patch.object(sending, "_standing_of", _standing(DraftStanding.OURS)) as standing:
        await sending.send_held(OWED)
    standing.assert_not_awaited()
    tasks.get.assert_awaited_once_with(ID, user_id=ME)
    asks.get.assert_awaited_once_with(ID, user_id=ME)


async def test_a_mail_whose_thread_is_gone_asks_nothing_any_more(asks: MagicMock) -> None:
    with (
        patch.object(sending, "_standing_of", _standing(None)),
        patch.object(sending, "_call", AsyncMock()) as call,
    ):
        await sending.send_held(OWED)
    call.assert_not_awaited()
    asks.delete.assert_awaited_once_with(ID, user_id=ME)


async def test_a_mail_that_left_is_no_ask_any_more(
    tasks: MagicMock, asks: MagicMock, shown: MagicMock
) -> None:
    with (
        patch.object(sending, "_standing_of", _standing(DraftStanding.OURS)),
        patch.object(sending, "_call", AsyncMock(return_value={})) as call,
    ):
        await sending.send_held(OWED)
    call.assert_awaited_once_with(TASK, GMAIL_SEND_DRAFT_TOOL, {"draft_id": "r1"})
    asks.delete.assert_awaited_once_with(ID, user_id=ME)
    assert last_await(tasks.update).kwargs["user_id"] == ME
    shown.assert_called_once_with(ME)


@pytest.mark.parametrize("kept", [None, MailThread(last_message_id="m1")])
async def test_with_no_draft_on_the_thread_nothing_is_sent(
    tasks: MagicMock, kept: MailThread | None
) -> None:
    tasks.mail_thread = AsyncMock(return_value=kept)
    with patch.object(sending, "_call", AsyncMock(return_value={})) as call:
        assert await sending._send(TASK, MAIL) is False
        assert await sending._standing_of(TASK) is None
    call.assert_not_awaited()


async def test_words_gmail_did_not_take_are_not_sent_as_gaias(
    asks: MagicMock, shown: MagicMock
) -> None:
    reworded = MAIL.model_copy(update={"body": "On Friday.", "is_reworded": True})
    asks.get.return_value = _ask(draft=reworded, send_at=AT)
    with (
        patch.object(sending, "_standing_of", _standing(DraftStanding.OURS)),
        patch.object(sending, "_call", AsyncMock(return_value=None)) as call,
    ):
        await sending.send_held(OWED)
    assert [each.args[1] for each in call.await_args_list] == [GMAIL_UPDATE_DRAFT_TOOL]
    asks.update.assert_awaited_once_with(
        ID,
        user_id=ME,
        update=KeptAskUpdate(send_at=None, problem="Gmail didn't send this. Try again."),
    )
    shown.assert_called_once_with(ME)


async def test_a_reworded_new_mail_is_still_followed_on_its_own_thread(tasks: MagicMock) -> None:
    reworded = MAIL.model_copy(update={"body": "On Friday.", "is_reworded": True})
    written = {"id": "r1", "message": {"id": "d2", "threadId": "t9"}}
    with patch.object(sending, "_call", AsyncMock(return_value=written)):
        assert await sending._send(TASK, reworded) is True
    task_id, thread = last_await(tasks.keep_mail_thread).args
    assert (task_id, thread.draft) == (ID, SAVED.model_copy(update={"draft_message_id": "d2"}))


async def test_the_draft_is_looked_for_in_the_account_its_thread_is_in() -> None:
    head = MagicMock()
    with (
        patch.object(sending, "read_head", AsyncMock(return_value=head)) as read,
        patch.object(sending, "read_standing", _standing(DraftStanding.THEIRS)) as standing,
    ):
        assert await sending._standing_of(TASK) is DraftStanding.THEIRS
    read.assert_awaited_once_with(ME, "t1", "ca_2")
    standing.assert_awaited_once_with(TASK, THREAD, head)


async def test_gmail_is_called_as_the_user_on_that_account_and_may_write() -> None:
    config = MagicMock()
    with (
        patch.object(sending, "dispatch_tool", AsyncMock(return_value=SENT)) as dispatch,
        patch.object(sending, "dispatch_config_for", AsyncMock(return_value=config)) as made,
    ):
        assert await sending._call(TASK, "GMAIL_SEND_DRAFT", {"draft_id": "r1"}) == {"id": "m2"}
    dispatch.assert_awaited_once_with(
        user_id=ME,
        tool_name="GMAIL_SEND_DRAFT",
        data={"draft_id": "r1"},
        config=config,
        account="ca_2",
        space=ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL),
    )
    made.assert_awaited_once_with(ME)


async def test_a_call_gmail_never_answered_is_tried_again_by_name() -> None:
    lost = DispatchError(kind=DispatchErrorKind.TIMEOUT, detail="No", hint="Stop")
    result = ToolExecutionResult(ok=False, resolved_name="x", error=lost)
    with (
        patch.object(sending, "dispatch_tool", AsyncMock(return_value=result)),
        patch.object(sending, "dispatch_config_for", AsyncMock()),
        pytest.raises(sending.DraftSendUnsureError, match=r"^GMAIL_SEND_DRAFT$"),
    ):
        await sending._call(TASK, "GMAIL_SEND_DRAFT", {})
