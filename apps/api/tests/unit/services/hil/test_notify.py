"""A pending approval wakes its user: a push keyed by the approval, plus their chat app when no bot follows the chat."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import NAMESPACE_URL, uuid5

from arq.connections import ArqRedis
from fakeredis.aioredis import FakeRedis
import pytest
import time_machine

from app.constants.chat import ConversationSource
from app.constants.notifications import (
    ASK_BATCH_SCHEDULED_KEY_PREFIX,
    ASK_BATCH_SCHEDULED_MARGIN,
    ASK_BATCH_TASK,
    ASK_BATCH_WINDOW,
    ASK_HANDOFFS_KEY_PREFIX,
    ASK_HANDOFFS_TTL_SECONDS,
    NotificationChannel,
    NotificationKind,
)
from app.constants.waits import WaitCondition, WaiterKind
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import ChatChannel, InApp, ProactiveTarget
from app.services.hil.notify import (
    PendingHandoffAsk,
    clear_handoff_asks,
    notify_approval_pending,
    notify_question_pending,
    pending_handoff_asks,
    queue_handoff_ask,
    schedule_ask_batch,
)
from app.services.hil.utils import GatedApproval, GatedCall
from tests.factories import stable_object_id

from .conftest import CONVERSATION_ID, USER_ID

MODULE = "app.services.hil.notify"
UNWATCHED = "app.services.delivery.unwatched"
QUESTION_ID = stable_object_id("q1")

APPROVAL = GatedApproval(
    approval_id="ap_1",
    stream_id="stream-1",
    user_id=USER_ID,
    conversation_id=CONVERSATION_ID,
    tool_call=GatedCall(name="GMAIL_SEND_EMAIL", id="call-1", args={"to": "bob@x.com"}),
    summary="Send the deck to Bob",
    question="OK to send the deck to Bob?",
    integration_name="Gmail",
)


def _request(channels: list[ChannelConfig]) -> NotificationRequest:
    return NotificationRequest(
        id=str(uuid5(NAMESPACE_URL, f"gaia-notification:{USER_ID}:approval:ap_1:")),
        user_id=USER_ID,
        source=NotificationSourceEnum.APPROVAL,
        channels=channels,
        content=NotificationContent(title="GAIA needs your approval", body="Send the deck to Bob"),
        details=ApprovalNotification(
            kind=NotificationKind.APPROVAL, conversation_id=CONVERSATION_ID, approval_id="ap_1"
        ),
        message="OK to send the deck to Bob?",
    )


@contextmanager
def _user_whose_chat_app_is_telegram(
    source: ConversationSource, *, followed: bool = True
) -> Iterator[AsyncMock]:
    """Only USER_ID's own conversation has a source, and only USER_ID reaches Telegram; followed says whether a bot session follows it."""

    async def get_source(conversation_id: str, *, user_id: str) -> ConversationSource | None:
        return source if (conversation_id, user_id) == (CONVERSATION_ID, USER_ID) else None

    async def resolve_proactive_target(user_id: str) -> ProactiveTarget:
        if user_id == USER_ID:
            return ChatChannel(
                source=ConversationSource.TELEGRAM, platform_user_id="tg-1", basis="priority"
            )
        return InApp(reason="no_chat_app")

    with (
        patch(f"{UNWATCHED}.conversation_repository.get_source", new=get_source),
        patch(f"{UNWATCHED}.resolve_proactive_target", new=resolve_proactive_target),
        patch(
            f"{UNWATCHED}.followed_session",
            new=AsyncMock(return_value=MagicMock() if followed else None),
        ),
        patch(f"{MODULE}.notification_service.notify", new=AsyncMock()) as notify,
        patch(f"{MODULE}.approval_ledger_repository.address", new=AsyncMock()) as address,
    ):
        notify.address = address
        yield notify


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_a_bot_followed_chat_is_only_pushed() -> None:
    with _user_whose_chat_app_is_telegram(ConversationSource.TELEGRAM) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(_request([ChannelConfig(channel_type="push")]))
    # The bot already renders it in the chat it follows: nothing is addressed elsewhere.
    notify.address.assert_not_awaited()


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_a_bot_chat_no_session_follows_also_goes_to_the_users_chat_app() -> (
    None
):
    """After /new, a merged DM or an unlink, nothing renders the old chat: only the push reached the user."""
    with _user_whose_chat_app_is_telegram(ConversationSource.TELEGRAM, followed=False) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(
        _request(
            [
                ChannelConfig(channel_type="push"),
                ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
            ]
        )
    )


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_background_work_also_goes_to_the_users_chat_app() -> None:
    with _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(
        _request(
            [
                ChannelConfig(channel_type="push"),
                ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
            ]
        )
    )
    # The chat message is the question alone: a reply there decides it (open_items.py).
    assert notify.await_args.args[0].message == "OK to send the deck to Bob?"
    notify.address.assert_awaited_once_with("ap_1", f"telegram:{USER_ID}")


def _asked() -> WaitDocument:
    return WaitDocument(
        id=QUESTION_ID,
        user_id=USER_ID,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=CONVERSATION_ID,
        subject_name="Which calendar?",
        waiter=WaiterKind.TODO,
        waiter_id="todo-1",
        created_at=datetime(2026, 11, 14, 11, 0, tzinfo=UTC),
    )


async def test_a_question_from_background_work_is_queued_not_sent(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND) as notify,
        patch(
            f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)
        ) as queue,
    ):
        await notify_question_pending(_asked())

    queue.assert_awaited_once_with(_asked())
    notify.assert_not_awaited()
    [job] = await arq_queue.queued_jobs()
    assert (job.function, job.args) == (ASK_BATCH_TASK, (USER_ID,))
    # One job per user, run once the window has passed, and marked as waiting until it starts.
    assert job.score - int(job.enqueue_time.timestamp() * 1000) == int(
        ASK_BATCH_WINDOW.total_seconds() * 1000
    )
    mark = f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{USER_ID}"
    assert await fake_redis.get(mark) == "1"
    assert await fake_redis.ttl(mark) == int(
        (ASK_BATCH_WINDOW + ASK_BATCH_SCHEDULED_MARGIN).total_seconds()
    )


async def test_five_questions_inside_one_window_are_one_queued_job(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)),
    ):
        for _ in range(5):
            await notify_question_pending(_asked())

    assert len(await arq_queue.queued_jobs()) == 1


async def test_a_question_already_queued_or_told_is_not_queued_again(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=False)),
    ):
        await notify_question_pending(_asked())

    assert await arq_queue.queued_jobs() == []


async def test_a_question_in_a_chat_its_bot_follows_is_not_queued(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.TELEGRAM) as notify,
        patch(
            f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)
        ) as queue,
    ):
        await notify_question_pending(_asked())

    queue.assert_not_awaited()
    notify.assert_not_awaited()
    assert await arq_queue.queued_jobs() == []


async def test_a_browser_ask_is_kept_for_the_batch_until_it_is_told(
    fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    ask = PendingHandoffAsk(
        conversation_id="c1",
        text="Sign in",
        link_label="Open the browser",
        link_url="https://live.test/u",
    )

    await queue_handoff_ask(USER_ID, "h1", ask)
    await queue_handoff_ask(USER_ID, "h1", ask)

    assert await pending_handoff_asks(USER_ID) == {"h1": ask}
    assert await pending_handoff_asks("someone-else") == {}
    assert await fake_redis.ttl(f"{ASK_HANDOFFS_KEY_PREFIX}{USER_ID}") == ASK_HANDOFFS_TTL_SECONDS
    [job] = await arq_queue.queued_jobs()
    assert job.args == (USER_ID,)

    await clear_handoff_asks(USER_ID, ["h1"])
    assert await pending_handoff_asks(USER_ID) == {}


async def test_a_job_that_cannot_be_queued_leaves_no_mark_that_would_silence_the_user(
    fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    with (
        patch(f"{MODULE}.enqueue_worker_job", new=AsyncMock(side_effect=ConnectionError("down"))),
        pytest.raises(ConnectionError),
    ):
        await schedule_ask_batch(USER_ID)

    assert await fake_redis.exists(f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{USER_ID}") == 0


async def test_a_connection_the_question_waits_on_is_queued_with_it(arq_queue: ArqRedis) -> None:
    connection = _asked().model_copy(
        update={
            "id": stable_object_id("connection"),
            "condition": WaitCondition.INTEGRATION_CONNECTED,
            "subject_id": "notion",
        }
    )
    queue = AsyncMock(return_value=True)
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=queue),
    ):
        await notify_question_pending(_asked(), connection)

    assert [call.args[0].id for call in queue.await_args_list] == [QUESTION_ID, connection.id]
