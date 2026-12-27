"""A pending approval wakes its user: a push keyed by the approval, plus their chat app when no bot follows the chat.

Code hands GAIA facts and links only; no producer here words the message.
"""

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import NAMESPACE_URL, uuid5

from arq.connections import ArqRedis
from fakeredis.aioredis import FakeRedis
import pytest
import time_machine

from app.constants.browser import HandoffMode
from app.constants.chat import ConversationSource
from app.constants.notifications import (
    ASK_BATCH_SCHEDULED_KEY_PREFIX,
    ASK_BATCH_SCHEDULED_MARGIN,
    ASK_BATCH_TASK,
    ASK_HANDOFFS_KEY_PREFIX,
    ASK_HANDOFFS_TTL_SECONDS,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.waits import WaitCondition, WaiterKind
from app.models.ask_file_models import AskedFile
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import ChannelConfig, NotificationSourceEnum
from app.models.tell_models import ApprovalAsk, AskedWhere, BrowserAsk, Tell
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import ChatChannel, InApp, Phone, ProactiveTarget
from app.services.hil.notify import (
    PendingHandoffAsk,
    finish_handoff_asks,
    notify_approval_pending,
    notify_question_pending,
    queue_handoff_ask,
    release_handoff_asks,
    schedule_ask_batch,
    take_handoff_asks,
)
from app.services.hil.utils import GatedApproval, GatedCall
from tests.factories import stable_object_id
from tests.helpers import last_await

from .conftest import CONVERSATION_ID, USER_ID

MODULE = "app.services.hil.notify"
UNWATCHED = "app.services.delivery.unwatched"
TELEGRAM = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
QUESTION_ID = stable_object_id("q1")

FILES = ("deck.pdf", "terms.pdf")

APPROVAL = GatedApproval(
    approval_id="ap_1",
    stream_id="stream-1",
    user_id=USER_ID,
    conversation_id=CONVERSATION_ID,
    tool_call=GatedCall(name="GMAIL_SEND_EMAIL", id="call-1", args={"to": "bob@x.com"}),
    summary="Email bob@x.com",
    description=ApprovalDescription(
        action="Send an email",
        headline="Email bob@x.com",
        details=[ApprovalDetail(label="Message", value="“The deck”", expandable=True)],
        changes=[ApprovalDetail(label="To", value="bob@x.com")],
        files=[AskedFile(id=name, name=name, type="application/pdf") for name in FILES],
    ),
    integration_name="Gmail",
)


def _tell(
    channel: NotificationChannel,
    answered: AskedWhere,
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE,
) -> Tell:
    return Tell(
        id=str(uuid5(NAMESPACE_URL, f"gaia-notification:{USER_ID}:approval:ap_1:")),
        user_id=USER_ID,
        conversation_id=CONVERSATION_ID,
        facts=(
            ApprovalAsk(
                action="Email bob@x.com",
                details=(
                    ApprovalDetail(label="Message", value="“The deck”", expandable=True),
                    ApprovalDetail(label="Files", value="deck.pdf, terms.pdf"),
                ),
                changes=(ApprovalDetail(label="To", value="bob@x.com"),),
                integration="Gmail",
                answered=answered,
            ),
        ),
        source=NotificationSourceEnum.APPROVAL,
        channels=(ChannelConfig(channel_type=channel),),
        message_class=message_class,
        details=ApprovalNotification(
            kind=NotificationKind.APPROVAL, conversation_id=CONVERSATION_ID, approval_id="ap_1"
        ),
    )


@contextmanager
def _user_reached_on(
    source: ConversationSource, *, followed: bool = True, place: ProactiveTarget = TELEGRAM
) -> Generator[AsyncMock]:
    """Only USER_ID's own conversation has a source, and only USER_ID is reached; followed says whether a bot session follows it."""

    async def get_source(conversation_id: str, *, user_id: str) -> ConversationSource | None:
        return source if (conversation_id, user_id) == (CONVERSATION_ID, USER_ID) else None

    async def resolve_proactive_target(user_id: str) -> ProactiveTarget:
        if user_id == USER_ID:
            return place
        return InApp()

    with (
        patch(f"{UNWATCHED}.conversation_repository.get_source", new=get_source),
        patch(f"{UNWATCHED}.resolve_proactive_target", new=resolve_proactive_target),
        patch(
            f"{UNWATCHED}.followed_session",
            new=AsyncMock(return_value=MagicMock() if followed else None),
        ),
        patch(f"{MODULE}.tell_user", new=AsyncMock()) as tell,
        patch(f"{MODULE}.conversation_repository.get_task_id", new=AsyncMock(return_value=None)),
        patch(f"{MODULE}.approval_ledger_repository.address", new=AsyncMock()) as address,
    ):
        tell.address = address
        yield tell


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_a_bot_already_asks_in_its_chat_is_told_nowhere_else() -> None:
    with _user_reached_on(ConversationSource.TELEGRAM) as tell:
        await notify_approval_pending(APPROVAL)

    tell.assert_not_awaited()
    tell.address.assert_not_awaited()


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
@pytest.mark.parametrize("source", [ConversationSource.WEB, ConversationSource.MOBILE])
async def test_an_approval_in_the_apps_own_chat_wakes_the_phone_whatever_leads_the_order(
    source: ConversationSource,
) -> None:
    """Only once nobody has read it there. The user asked for this just now, so quiet hours do not hush it."""
    with (
        _user_reached_on(source) as tell,
        patch(f"{MODULE}.ring_for_approval", new=AsyncMock()) as ring,
    ):
        await notify_approval_pending(APPROVAL)

    ring.assert_awaited_once_with(
        CONVERSATION_ID,
        "ap_1",
        _tell(NotificationChannel.MOBILE, AskedWhere.IN_GAIA, ProactiveMessageClass.USER_TRIGGERED),
    )
    tell.assert_not_awaited()
    tell.address.assert_not_awaited()


async def test_background_works_approval_is_told_at_once_even_with_no_place_in_reach() -> None:
    with (
        _user_reached_on(ConversationSource.BACKGROUND, place=InApp()) as tell,
        patch(f"{MODULE}.ring_for_approval", new=AsyncMock()) as ring,
    ):
        await notify_approval_pending(APPROVAL)

    tell.assert_awaited_once_with(
        _tell(NotificationChannel.MOBILE, AskedWhere.IN_GAIA, ProactiveMessageClass.USER_TRIGGERED)
    )
    ring.assert_not_awaited()


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_background_works_approval_goes_to_the_phone_alone_when_it_leads() -> None:
    with _user_reached_on(ConversationSource.BACKGROUND, place=Phone()) as tell:
        await notify_approval_pending(APPROVAL)

    tell.assert_awaited_once_with(_tell(NotificationChannel.MOBILE, AskedWhere.IN_GAIA))
    # Its card answers it in GAIA: no chat app's reply does.
    tell.address.assert_not_awaited()


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
@pytest.mark.parametrize(
    ("source", "followed"),
    [(ConversationSource.TELEGRAM, False), (ConversationSource.BACKGROUND, True)],
    ids=["chat-no-session-follows", "background-work"],
)
async def test_an_approval_nobody_follows_goes_to_the_chat_app_as_a_reply_with_no_link(
    source: ConversationSource, followed: bool
) -> None:
    """A reply in that chat decides it, so the message carries no link to the conversation."""
    with _user_reached_on(source, followed=followed) as tell:
        await notify_approval_pending(APPROVAL)

    tell.assert_awaited_once_with(_tell(NotificationChannel.TELEGRAM, AskedWhere.REPLY_HERE))
    assert last_await(tell).args[0].links == ()
    tell.address.assert_awaited_once_with("ap_1", f"telegram:{USER_ID}")


def _asked() -> WaitDocument:
    return WaitDocument(
        id=QUESTION_ID,
        user_id=USER_ID,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=CONVERSATION_ID,
        subject_name="Which calendar?",
        waiter=WaiterKind.TASK,
        waiter_id="task-1",
        created_at=datetime(2026, 11, 14, 11, 0, tzinfo=UTC),
    )


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_a_lone_question_from_background_work_goes_to_its_batch_with_no_delay(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_reached_on(ConversationSource.BACKGROUND) as tell,
        patch(
            f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)
        ) as queue,
    ):
        await notify_question_pending(_asked())

    queue.assert_awaited_once_with(_asked())
    tell.assert_not_awaited()
    [job] = await arq_queue.queued_jobs()
    assert (job.function, job.args) == (ASK_BATCH_TASK, (USER_ID,))
    # One job per user, run at once, and marked as waiting until it starts.
    assert job.score == int(job.enqueue_time.timestamp() * 1000)
    mark = f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{USER_ID}"
    assert await fake_redis.get(mark) == "1"
    assert await fake_redis.ttl(mark) == int(ASK_BATCH_SCHEDULED_MARGIN.total_seconds())


async def test_five_questions_queued_before_their_batch_starts_are_one_job(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_reached_on(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)),
    ):
        for _ in range(5):
            await notify_question_pending(_asked())

    assert len(await arq_queue.queued_jobs()) == 1


async def test_a_question_already_told_is_not_queued_again(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_reached_on(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=False)),
    ):
        await notify_question_pending(_asked())

    assert await arq_queue.queued_jobs() == []


async def test_a_question_in_a_chat_its_bot_follows_is_not_queued(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    with (
        _user_reached_on(ConversationSource.TELEGRAM) as tell,
        patch(
            f"{MODULE}.wait_repository.queue_announcement", new=AsyncMock(return_value=True)
        ) as queue,
    ):
        await notify_question_pending(_asked())

    queue.assert_not_awaited()
    tell.assert_not_awaited()
    assert await arq_queue.queued_jobs() == []


async def test_a_connection_the_question_waits_on_is_queued_with_it(
    arq_queue: ArqRedis, fake_redis: FakeRedis
) -> None:
    connection = _asked().model_copy(
        update={
            "id": stable_object_id("connection"),
            "condition": WaitCondition.INTEGRATION_CONNECTED,
            "subject_id": "notion",
        }
    )
    queue = AsyncMock(return_value=True)
    with (
        _user_reached_on(ConversationSource.BACKGROUND),
        patch(f"{MODULE}.wait_repository.queue_announcement", new=queue),
    ):
        await notify_question_pending(_asked(), connection)

    assert [call.args[0].id for call in queue.await_args_list] == [QUESTION_ID, connection.id]
    # Both are queued before the one batch job is, so they go out as one message.
    assert len(await arq_queue.queued_jobs()) == 1


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_a_browser_ask_is_kept_for_the_batch_until_it_is_told(
    fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    ask = PendingHandoffAsk(
        conversation_id="c1",
        ask=BrowserAsk(step="Sign in", mode=HandoffMode.TAKE_OVER, answered=AskedWhere.IN_GAIA),
    )

    await queue_handoff_ask(USER_ID, "h1", ask)
    await queue_handoff_ask(USER_ID, "h1", ask)

    assert await fake_redis.ttl(f"{ASK_HANDOFFS_KEY_PREFIX}{USER_ID}") == ASK_HANDOFFS_TTL_SECONDS
    [job] = await arq_queue.queued_jobs()
    assert job.args == (USER_ID,)
    assert await take_handoff_asks("someone-else", "batch-0") == {}

    # A batch takes them under its own lease: another batch finds none, the same batch's retry
    # finds the same ones and none queued since, and finishing releases the lease.
    assert await take_handoff_asks(USER_ID, "batch-1") == {"h1": ask}
    assert await take_handoff_asks(USER_ID, "batch-2") == {}
    later = ask.model_copy(update={"conversation_id": "c2"})
    await queue_handoff_ask(USER_ID, "h2", later)
    assert await take_handoff_asks(USER_ID, "batch-1") == {"h1": ask}
    assert await take_handoff_asks(USER_ID, "batch-3") == {"h2": later}
    await finish_handoff_asks(USER_ID, "batch-1")
    assert await take_handoff_asks(USER_ID, "batch-1") == {}

    # A batch that gives up before handing over puts its steps back for the next batch.
    await release_handoff_asks(USER_ID, "batch-3")
    assert await take_handoff_asks(USER_ID, "batch-4") == {"h2": later}


async def test_a_job_that_cannot_be_queued_leaves_no_mark_that_would_silence_the_user(
    fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    with (
        patch(f"{MODULE}.enqueue_worker_job", new=AsyncMock(side_effect=ConnectionError("down"))),
        pytest.raises(ConnectionError),
    ):
        await schedule_ask_batch(USER_ID)

    assert await fake_redis.exists(f"{ASK_BATCH_SCHEDULED_KEY_PREFIX}{USER_ID}") == 0
