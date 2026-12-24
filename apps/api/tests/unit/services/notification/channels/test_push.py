"""The phone channel: how each kind of news arrives on a phone, what it says, opens and offers."""

from collections.abc import Iterator
import contextlib
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from fakeredis.aioredis import FakeRedis
import pytest
import time_machine

from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.push_policy import (
    PUSH_POLICY,
    ChatNews,
    Loudness,
    PushCategory,
    PushChannel,
    PushScreen,
)
from app.models.conversation_log_models import Notice, NoticeLink
from app.models.notification.details_models import (
    AgentMessageNotification,
    ApprovalNotification,
    BriefEditionNotification,
    BriefNoteNotification,
    BrowserStepNotification,
    DormantTodosNotification,
    NotificationDetails,
    QuestionNotification,
    ReminderNotification,
    TodoNotification,
    WorkflowCompletedNotification,
)
from app.models.notification.notification_models import (
    ActionConfig,
    ActionType,
    ChannelDeliveryStatus,
    NotificationAction,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    RedirectConfig,
)
from app.models.push_models import PushMessage
from app.services.notification import push_manner
from app.services.notification.channels import push
from app.services.notification.channels.push import PushChannelAdapter

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
TODO = TodoNotification(kind=NotificationKind.TODO, todo_id="t1")
DORMANT = DormantTodosNotification(kind=NotificationKind.DORMANT_TODOS, todo_count=2)
REMINDER = ReminderNotification(kind=NotificationKind.REMINDER, reminder_id="r1")
APPROVAL = ApprovalNotification(
    kind=NotificationKind.APPROVAL, conversation_id="c1", approval_id="ap_1"
)
BROWSER = BrowserStepNotification(kind=NotificationKind.BROWSER_STEP, conversation_id="c1")


def _request(
    details: NotificationDetails | None,
    *,
    message_class: ProactiveMessageClass = ProactiveMessageClass.ROUTINE,
    body: str = "It **dropped** to $412.",
    message: str | None = None,
    link: str | None = None,
    conversation_id: str | None = None,
) -> NotificationRequest:
    button = NotificationAction(
        type=ActionType.REDIRECT,
        label="Open",
        config=ActionConfig(redirect=RedirectConfig(url=link or "")),
    )
    return NotificationRequest(
        id="n1",
        user_id="u1",
        source=NotificationSourceEnum.BACKGROUND_JOB,
        content=NotificationContent(
            title="Track the Lisbon flight", body=body, actions=[button] if link else None
        ),
        details=details,
        message=message,
        message_class=message_class,
        conversation_id=conversation_id,
    )


@pytest.fixture(autouse=True)
def quiet() -> Iterator[AsyncMock]:
    """Set the user's clock outside quiet hours; a test puts it inside by naming their end."""
    with patch.object(push_manner, "quiet_hours_end", AsyncMock(return_value=None)) as end:
        yield end


async def _push(request: NotificationRequest) -> PushMessage:
    return (await PushChannelAdapter().transform(request)).message


def test_every_kind_says_how_it_behaves_on_a_phone() -> None:
    assert set(PUSH_POLICY) == {*NotificationKind, *ChatNews}


def test_only_news_that_names_its_kind_goes_to_a_phone() -> None:
    assert PushChannelAdapter().can_handle(_request(TODO)) is True
    assert PushChannelAdapter().can_handle(_request(None)) is False


async def test_a_push_without_a_kind_fails_loudly() -> None:
    with pytest.raises(TypeError, match="n1 names no kind"):
        await PushChannelAdapter().transform(_request(None))


async def test_news_is_said_in_plain_words_and_kept_in_full_in_the_phones_chat() -> None:
    news = await PushChannelAdapter().transform(_request(TODO, link="https://x.test/t1"))

    assert (news.message.title, news.message.body) == (
        "Track the Lisbon flight",
        "It dropped to $412.",
    )
    assert news.message.data.model_dump(exclude_none=True) == {
        "notification_id": "n1",
        "user_id": "u1",
        "kind": NotificationKind.TODO,
        "opens": PushScreen.CHAT,
    }
    assert news.notice == Notice(
        id="notice:n1",
        text="It **dropped** to $412.",
        origin='background_job "Track the Lisbon flight" (id n1)',
        links=(NoticeLink(label="Open", url="https://x.test/t1"),),
    )


async def test_a_long_message_is_cut_and_its_bubbles_are_lines() -> None:
    body = (await _push(_request(TODO, message="First.<NEW_MESSAGE_BREAK>" + "word " * 100))).body

    assert body.startswith("First.\nword word")
    assert body.endswith("word…")
    assert len(body) <= 240


@pytest.mark.parametrize(
    ("details", "opens"),
    [
        (APPROVAL, "c1"),
        (QuestionNotification(kind=NotificationKind.QUESTION, conversation_id="c1"), "c1"),
        (
            WorkflowCompletedNotification(
                kind=NotificationKind.WORKFLOW_COMPLETED, workflow_id="w1", conversation_id="c1"
            ),
            "c1",
        ),
        (BriefNoteNotification(kind=NotificationKind.BRIEFING_NOTE), "asked-in"),
    ],
)
async def test_news_its_own_chat_already_holds_opens_that_chat_and_is_kept_nowhere_else(
    details: NotificationDetails, opens: str
) -> None:
    news = await PushChannelAdapter().transform(_request(details, conversation_id="asked-in"))

    assert news.notice is None
    assert news.message.data.conversation_id == opens


async def test_a_push_carries_the_id_its_buttons_act_on() -> None:
    approval, reminder = await _push(_request(APPROVAL)), await _push(_request(REMINDER))

    assert (approval.data.approval_id, approval.data.reminder_id) == ("ap_1", None)
    assert (reminder.data.approval_id, reminder.data.reminder_id) == (None, "r1")
    assert (approval.category, reminder.category) == (PushCategory.APPROVAL, PushCategory.REMINDER)


async def test_only_a_browser_step_carries_its_link() -> None:
    live = "https://live.test/b1"

    assert (await _push(_request(BROWSER, link=live))).data.link == live
    assert (await _push(_request(BROWSER))).data.link is None
    assert (await _push(_request(TODO, link=live))).data.link is None


async def test_an_edition_is_headed_by_its_headline() -> None:
    edition = BriefEditionNotification.model_construct(
        kind=NotificationKind.BRIEFING_DAILY, brief_url="https://x.test/b"
    )
    body = "Two meetings, then a clear afternoon\n\nPriya moved 3 PM.\n\nGym at 6."

    sent = await _push(_request(edition, body=body))

    assert (sent.title, sent.body) == (
        "Two meetings, then a clear afternoon",
        "Priya moved 3 PM.\nGym at 6.",
    )


@pytest.mark.parametrize(
    ("message", "title", "body"),
    [
        ("Track the Lisbon flight\nBefore 6 PM", "Track the Lisbon flight", "Before 6 PM"),
        ("Track the Lisbon flight", None, "Track the Lisbon flight"),
    ],
)
async def test_a_reminder_never_says_its_title_twice(
    message: str, title: str | None, body: str
) -> None:
    """A chat gets the title and the body as one text; a push already shows the title above it."""
    sent = await _push(_request(REMINDER, message=message))

    assert (sent.title, sent.body) == (title, body)


@pytest.mark.parametrize(
    ("details", "message_class", "in_quiet_hours", "loudness", "channel"),
    [
        (TODO, ProactiveMessageClass.ROUTINE, False, Loudness.BUZZ, PushChannel.MESSAGES),
        (APPROVAL, ProactiveMessageClass.ROUTINE, False, Loudness.BUZZ, PushChannel.ASKS),
        (DORMANT, ProactiveMessageClass.ROUTINE, False, Loudness.QUIET, PushChannel.QUIET),
        # Routine news is not held through quiet hours: it arrives without a sound.
        (TODO, ProactiveMessageClass.ROUTINE, True, Loudness.QUIET, PushChannel.QUIET),
        (APPROVAL, ProactiveMessageClass.USER_TRIGGERED, True, Loudness.BUZZ, PushChannel.ASKS),
        (REMINDER, ProactiveMessageClass.USER_TIMED, True, Loudness.INTERRUPT, PushChannel.URGENT),
        (TODO, ProactiveMessageClass.URGENT, True, Loudness.INTERRUPT, PushChannel.URGENT),
        (BROWSER, ProactiveMessageClass.EXPIRING, True, Loudness.INTERRUPT, PushChannel.URGENT),
    ],
)
async def test_how_loud_it_is_follows_its_kind_its_urgency_and_the_users_quiet_hours(
    quiet: AsyncMock,
    details: NotificationDetails,
    message_class: ProactiveMessageClass,
    in_quiet_hours: bool,
    loudness: Loudness,
    channel: PushChannel,
) -> None:
    quiet.return_value = NOW if in_quiet_hours else None

    sent = await _push(_request(details, message_class=message_class))

    assert (sent.loudness, sent.channel) == (loudness, channel)
    assert all(call.args == ("u1",) for call in quiet.await_args_list)
    assert sent.sound is (loudness is not Loudness.QUIET)


@pytest.mark.parametrize(
    ("details", "message_class", "hours"),
    [
        (TODO, ProactiveMessageClass.ROUTINE, 24),
        (REMINDER, ProactiveMessageClass.USER_TIMED, 12),
        (APPROVAL, ProactiveMessageClass.ROUTINE, 6),
        (BROWSER, ProactiveMessageClass.EXPIRING, 1 / 6),
    ],
)
async def test_a_late_push_is_dropped_once_it_is_no_longer_worth_reading(
    details: NotificationDetails, message_class: ProactiveMessageClass, hours: float
) -> None:
    sent = await _push(_request(details, message_class=message_class))

    assert sent.ttl_seconds == hours * 3600


@dataclass
class World:
    """What delivering touches: the user's phones, the standing chat and the job queue."""

    phones: AsyncMock
    ports: MagicMock
    find_chat: AsyncMock
    log_notice: AsyncMock
    enqueue: AsyncMock

    def sent(self) -> list[PushMessage]:
        return [call.args[1] for call in self.enqueue.await_args_list]


@pytest.fixture
def world(fake_redis: FakeRedis) -> Iterator[World]:
    phones = AsyncMock(return_value=["ExponentPushToken[a]"])
    conversations = MagicMock(find_system_conversation=AsyncMock(return_value=None))
    log_notice = AsyncMock(return_value=MagicMock(conversation_id="from-gaia"))
    pool = MagicMock(enqueue_job=AsyncMock())
    with (
        patch.object(push, "phones_in_reach", phones),
        patch.object(push, "conversation_repository", conversations),
        patch.object(push, "log_in_system_conversation", log_notice),
        patch.object(push, "runtime_ports") as ports,
        patch.object(push_manner.RedisPoolManager, "get_pool", AsyncMock(return_value=pool)),
    ):
        yield World(
            phones, ports, conversations.find_system_conversation, log_notice, pool.enqueue_job
        )


async def _deliver(request: NotificationRequest) -> ChannelDeliveryStatus:
    adapter = PushChannelAdapter()
    return await adapter.deliver(await adapter.transform(request), "u1")


async def test_a_user_with_no_phone_is_skipped_and_nothing_is_logged(world: World) -> None:
    world.phones.return_value = []

    assert await _deliver(_request(TODO)) == ChannelDeliveryStatus(
        channel_type="mobile",
        status=NotificationStatus.FAILED,
        skipped=True,
        error_message="push: no registered device",
    )
    world.log_notice.assert_not_awaited()
    world.enqueue.assert_not_awaited()


@pytest.mark.parametrize("existing", [None, "from-gaia"])
@time_machine.travel(NOW, tick=False)
async def test_the_push_opens_the_standing_chat_its_message_was_logged_in(
    world: World, existing: str | None
) -> None:
    world.find_chat.return_value = MagicMock(conversation_id=existing) if existing else None

    status = await _deliver(_request(TODO))

    assert status == ChannelDeliveryStatus(
        channel_type="mobile", status=NotificationStatus.DELIVERED, delivered_at=NOW
    )
    world.find_chat.assert_awaited_once_with("u1", "from_gaia")
    assert world.log_notice.await_args is not None
    ports, chat, notice = world.log_notice.await_args.args
    assert ports is world.ports.return_value
    world.phones.assert_awaited_once_with("u1")
    assert tuple(chat) == ("u1", "From GAIA", "from_gaia", existing, None)
    assert notice.id == "notice:n1"
    (sent,) = world.sent()
    assert sent.data.conversation_id == "from-gaia"
    assert world.enqueue.await_args is not None
    assert world.enqueue.await_args.args[0] == "send_push"
    assert world.enqueue.await_args.kwargs["_job_id"] == "push:n1"


async def test_two_first_messages_at_once_share_one_chat(
    world: World, fake_redis: FakeRedis
) -> None:
    held: list[int] = []

    async def log_notice(*_: object) -> MagicMock:
        held.append(await fake_redis.exists("from_gaia_chat:u1"))
        return MagicMock(conversation_id="from-gaia")

    world.log_notice.side_effect = log_notice

    await _deliver(_request(TODO))

    assert held == [1]
    assert await fake_redis.exists("from_gaia_chat:u1") == 0


async def test_no_chat_is_opened_without_its_lock(world: World) -> None:
    """Two first messages at once would open two; a push that fails here goes to the user's next place."""
    with (
        patch.object(push.DistributedLock, "hold", lambda _: contextlib.nullcontext(False)),
        pytest.raises(
            RuntimeError, match=r"^the lock on the user's From GAIA chat could not be taken$"
        ),
    ):
        await _deliver(_request(TODO))

    world.find_chat.assert_not_awaited()
    world.enqueue.assert_not_awaited()


async def test_an_approval_is_not_repeated_in_the_standing_chat(world: World) -> None:
    await _deliver(_request(APPROVAL))

    world.log_notice.assert_not_awaited()
    assert world.sent()[0].data.conversation_id == "c1"


async def test_a_burst_makes_one_sound_and_never_hushes_what_must_interrupt(
    world: World, fake_redis: FakeRedis
) -> None:
    agent = AgentMessageNotification(kind=NotificationKind.AGENT_MESSAGE)
    await _deliver(_request(DORMANT))
    await _deliver(_request(TODO))
    await _deliver(_request(agent))
    await _deliver(_request(REMINDER, message_class=ProactiveMessageClass.USER_TIMED))

    assert [message.sound for message in world.sent()] == [False, True, False, True]
    assert await fake_redis.get("push_sound:u1") == "1"
    assert 0 < await fake_redis.ttl("push_sound:u1") <= 60
