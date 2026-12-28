"""What GAIA tells a user on its own reaches them only as the model wrote it, or not at all."""

from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

from arq import Retry
from prometheus_client import REGISTRY
import pytest

from app.agents.llm.client import metered_config
from app.constants.chat import ConversationSource
from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.notifications import (
    CHANNEL_TYPE_PUSH,
    TELL_JOB_PREFIX,
    TELL_MAX_TRIES,
    TELL_RETRY_DELAY,
    TELL_TASK,
    DeliveryChannelType,
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.timeline import Why
from app.db.repositories.notifications import notification_repository
from app.models.conversation_log_models import UserMessage
from app.models.hil_models import ApprovalDetail
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ActionStyle,
    ChannelConfig,
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
)
from app.models.tell_models import (
    ApprovalAsk,
    AskedWhere,
    HeldResults,
    MemoriesAdded,
    MemorySource,
    QuestionAsk,
    Tell,
    TellLink,
    WrittenTell,
)
from app.models.timeline_models import Outcome, done, failed, nothing
from app.services.conversation import metrics, tell, tell_queue, tell_writer
from app.services.conversation.metrics import TellOutcome, create_tell_series
from app.services.notification.orchestrator import Notified
from app.services.notification_service import notification_service
from app.utils.redis_utils import RedisPoolManager
from app.workers.tasks.tell_tasks import tell_user_job
from tests.factories import stable_object_id
from tests.helpers import last_await
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = pytest.mark.unit

USER_ID = stable_object_id("tell-user")
CHAT_URL = "/c/todo-chat"
LIVE_URL = "https://heygaia.test/live/s1"
APPROVAL = ApprovalAsk(
    action="Email bob@x.com about “Q3”",
    details=(ApprovalDetail(label="Message", value="“Numbers attached”"),),
    integration="Gmail",
    answered=AskedWhere.IN_GAIA,
)
QUESTION = QuestionAsk(question="Which calendar?", answered=AskedWhere.REPLY_HERE)
TELL = Tell(
    id="tell-1",
    user_id=USER_ID,
    conversation_id="todo-chat",
    facts=(APPROVAL, QUESTION),
    links=(
        TellLink(purpose=LinkPurpose.OPEN_CHAT, url=CHAT_URL),
        TellLink(purpose=LinkPurpose.LIVE_BROWSER, url=LIVE_URL),
    ),
    source=NotificationSourceEnum.APPROVAL,
    channels=(
        ChannelConfig(channel_type="push"),
        ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
    ),
    details=ApprovalNotification(
        kind=NotificationKind.APPROVAL, conversation_id="todo-chat", approval_id="ap-1"
    ),
    message_class=ProactiveMessageClass.EXPIRING,
)
WRITTEN = WrittenTell(
    title="Email to Bob waiting",
    message="Ready to send Bob the Q3 numbers. Okay to go? Also, which calendar?",
)


#: The channels TELL names, in order.
ROUTED: tuple[DeliveryChannelType, ...] = (CHANNEL_TYPE_PUSH, NotificationChannel.TELEGRAM)


def _notified(
    request: NotificationRequest, *statuses: NotificationStatus, held: bool = False
) -> Notified:
    """Return what notify answers: one status per channel the request was routed to."""
    return Notified(
        record=NotificationRecord(
            id=request.id,
            user_id=request.user_id,
            created_at=request.created_at,
            channels=[
                ChannelDeliveryStatus(channel_type=channel, status=status)
                for channel, status in zip(ROUTED, statuses, strict=False)
            ],
            original_request=request,
        ),
        target=None,
        held=held,
    )


@dataclass
class Delivery:
    """What delivery did with each sent tell in a test: a channel status each, and whether the send held it."""

    statuses: tuple[NotificationStatus, ...] = (NotificationStatus.DELIVERED,)
    held: bool = False


@pytest.fixture
def delivery(request: pytest.FixtureRequest) -> Delivery:
    """Return the tell's delivery: the default, or the case a test parametrizes indirectly."""
    return getattr(request, "param", Delivery())


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Stub the notification an earlier attempt stored: none, until a test sets its return value."""
    lookup = AsyncMock(return_value=None)
    monkeypatch.setattr(notification_repository, "get_for_user", lookup)
    return lookup


@pytest.fixture
def sent(
    monkeypatch: pytest.MonkeyPatch,
    delivery: Delivery,
    stored: AsyncMock,
) -> list[NotificationRequest]:
    delivered: list[NotificationRequest] = []

    async def notify(request: NotificationRequest) -> Notified:
        delivered.append(request)
        return _notified(request, *delivery.statuses, held=delivery.held)

    monkeypatch.setattr(notification_service, "notify", notify)
    return delivered


def _tells(outcome: TellOutcome) -> float:
    return REGISTRY.get_sample_value("gaia_tell_total", {"outcome": outcome.value}) or 0.0


@pytest.mark.parametrize(
    ("delivery", "counted"),
    [
        (
            Delivery((NotificationStatus.FAILED, NotificationStatus.DELIVERED)),
            TellOutcome.SENT,
        ),
        (
            Delivery((NotificationStatus.FAILED, NotificationStatus.PENDING), held=True),
            TellOutcome.HELD,
        ),
        (Delivery((NotificationStatus.FAILED, NotificationStatus.FAILED)), TellOutcome.FAILED),
        # A claim an earlier attempt left unfinished reads PENDING but was never scheduled.
        (Delivery((NotificationStatus.FAILED, NotificationStatus.PENDING)), TellOutcome.FAILED),
    ],
    indirect=["delivery"],
    ids=[
        "one-channel-reached-them",
        "held-for-quiet-hours",
        "refused-everywhere",
        "unfinished-claim-is-not-a-hold",
    ],
)
async def test_a_tell_is_counted_by_what_delivery_did_not_by_the_call_returning(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    delivery: Delivery,
    monkeypatch: pytest.MonkeyPatch,
    counted: TellOutcome,
) -> None:
    """A Telegram post that failed once counted as sent, so no alert fired for a tell nobody got."""
    monkeypatch.setattr(tell_writer, "ainvoke_structured", AsyncMock(return_value=WRITTEN))
    logged = MagicMock()
    monkeypatch.setattr(tell_writer, "log", logged)
    before = {outcome: _tells(outcome) for outcome in TellOutcome}

    assert await tell.write_and_send(TELL) is counted

    assert {outcome: _tells(outcome) - before[outcome] for outcome in TellOutcome} == {
        outcome: float(outcome is counted) for outcome in TellOutcome
    }
    if counted is TellOutcome.FAILED:
        [failed] = logged.error.call_args_list
        assert (failed.kwargs["error_type"], failed.kwargs["error"]) == (
            "TellNotDelivered",
            "push, telegram",
        )


def _failed_tells() -> float:
    return REGISTRY.get_sample_value("gaia_tell_total", {"outcome": "failed"}) or 0.0


async def test_a_tell_is_one_job_keyed_by_its_id() -> None:
    pool = object()
    enqueue = AsyncMock()
    with (
        patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)),
        patch.object(tell_queue, "enqueue_worker_job", enqueue),
    ):
        await tell_queue.tell_user(TELL)

    enqueue.assert_awaited_once_with(pool, TELL_TASK, TELL, _job_id=f"{TELL_JOB_PREFIX}tell-1")


async def test_the_user_reads_only_what_the_model_wrote_from_the_facts(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A full window of turns: the oldest one in it still reaches the writer.
    for n in range(1, RECENT_TURNS_LOOKBACK_SEQS + 1):
        await conversation_runtime.log.append(
            "todo-chat",
            USER_ID,
            UserMessage(id=f"m{n}", text=f"turn {n}", surface=ConversationSource.TELEGRAM),
        )
    writer = AsyncMock(return_value=WRITTEN)
    monkeypatch.setattr(tell_writer, "ainvoke_structured", writer)

    assert await tell_user_job({"job_try": 1}, TELL) == done()

    [request] = sent
    assert (request.message, request.content.title, request.content.body) == (
        WRITTEN.message,
        WRITTEN.title,
        WRITTEN.message,
    )
    assert (
        request.id,
        request.channels,
        request.details,
        request.message_class,
        request.conversation_id,
    ) == (
        TELL.id,
        list(TELL.channels),
        TELL.details,
        ProactiveMessageClass.EXPIRING,
        "todo-chat",
    )
    # The comms voice writes it, metered to the user; never a template to fill.
    schema, prompt = last_await(writer).args
    assert schema is WrittenTell
    assert last_await(writer).kwargs == {"label": TELL_TASK, "config": metered_config(USER_ID)}
    # One fact and one turn per line, the whole window from its oldest turn to the newest.
    assert f"{APPROVAL.model_dump_json()}\n{QUESTION.model_dump_json()}" in prompt
    # The links ride as buttons the delivery layer attaches; the writer only hears they exist.
    assert CHAT_URL not in prompt
    assert LIVE_URL not in prompt
    assert "Buttons under your message: Open in GAIA, Open the browser." in prompt
    assert [
        (
            action.label,
            action.style,
            action.config.redirect.url,
            action.config.redirect.open_in_new_tab,
        )
        for action in request.content.actions or []
        if action.config.redirect
    ] == [
        ("Open in GAIA", ActionStyle.PRIMARY, CHAT_URL, False),
        ("Open the browser", ActionStyle.PRIMARY, LIVE_URL, True),
    ]
    assert "user: turn 1\nuser: turn 2" in prompt
    assert prompt.endswith(f"user: turn {RECENT_TURNS_LOOKBACK_SEQS}")


@pytest.mark.parametrize(
    ("delivery", "returned"),
    [
        (Delivery((NotificationStatus.PENDING,), held=True), nothing(Why.QUIET_HOURS)),
        (
            Delivery((NotificationStatus.FAILED,)),
            failed(Why.SERVICE_REJECTED, "no chat app or phone took it"),
        ),
    ],
    indirect=["delivery"],
    ids=["held-for-quiet-hours", "refused-everywhere"],
)
async def test_the_job_returns_how_delivery_ended_and_never_retries_a_refusal(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    delivery: Delivery,
    monkeypatch: pytest.MonkeyPatch,
    returned: Outcome,
) -> None:
    monkeypatch.setattr(tell_writer, "ainvoke_structured", AsyncMock(return_value=WRITTEN))

    assert await tell_user_job({"job_try": 1}, TELL) == returned
    assert len(sent) == 1


async def test_a_retry_resumes_the_stored_notification_without_writing_it_again(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    stored: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Delivery committed but the broadcast failed: the retry must not need the model to recover."""
    first = NotificationRequest(
        id=TELL.id,
        user_id=USER_ID,
        source=TELL.source,
        content=NotificationContent(title="Written once", body="Written once"),
        details=TELL.details,
    )
    stored.return_value = _notified(first, NotificationStatus.DELIVERED).record
    writer = AsyncMock(side_effect=TimeoutError("provider down"))
    monkeypatch.setattr(tell_writer, "ainvoke_structured", writer)

    assert await tell_user_job({"job_try": 2}, TELL) == done()

    stored.assert_awaited_once_with(TELL.id, USER_ID)
    assert sent == [first]
    writer.assert_not_awaited()


async def test_when_the_model_stays_down_the_ask_still_reaches_the_user_in_its_own_words(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tell_writer, "ainvoke_structured", AsyncMock(side_effect=TimeoutError("provider down"))
    )
    failed_before = _failed_tells()
    logged = MagicMock()
    monkeypatch.setattr(tell_writer, "log", logged)

    defers = []
    for job_try in range(1, TELL_MAX_TRIES):
        with pytest.raises(Retry) as retried:
            await tell_user_job({"job_try": job_try}, TELL)
        defers.append(retried.value.defer_score)
    # Backs off: 15 s, then doubling, a few minutes in all.
    assert defers == [
        int((TELL_RETRY_DELAY * 2**n).total_seconds() * 1000) for n in range(TELL_MAX_TRIES - 1)
    ]
    assert _failed_tells() == failed_before

    outcome = await tell_user_job({"job_try": TELL_MAX_TRIES}, TELL)

    assert outcome == done()
    # Facts, never model words: the run's own question and action, with the chat button.
    [request] = sent
    assert request.message == (
        "I need your OK for this: Email bob@x.com about “Q3”\n"
        "I need your answer on this: Which calendar?"
    )
    assert [a.config.redirect.url for a in request.content.actions or [] if a.config.redirect] == [
        CHAT_URL,
        LIVE_URL,
    ]
    assert _failed_tells() == failed_before + 1
    assert logged.error.call_args.kwargs["error_type"] == "TimeoutError"


async def test_a_tell_that_is_no_ask_is_not_sent_in_fallback_when_the_model_stays_down(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tell_writer, "ainvoke_structured", AsyncMock(side_effect=TimeoutError("provider down"))
    )
    held_results = TELL.model_copy(update={"facts": (HeldResults(results=("a: b",)),)})

    outcome = await tell_user_job({"job_try": TELL_MAX_TRIES}, held_results)

    assert outcome == failed(Why.SERVICE_REJECTED, "no chat app or phone took it")
    assert sent == []


async def test_a_fact_of_no_conversation_is_routed_by_the_pipeline_with_its_kind_and_weight(
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routed = Tell(
        id="tell-2",
        user_id=USER_ID,
        facts=(HeldResults(results=("Acme lead: a new inbound lead",)),),
        source=NotificationSourceEnum.BACKGROUND_JOB,
        type=NotificationType.SUCCESS,
        priority=2,
    )
    writer = AsyncMock(return_value=WrittenTell(title="Leads", message="A new lead came in."))
    monkeypatch.setattr(tell_writer, "ainvoke_structured", writer)

    await tell.write_and_send(routed)

    [request] = sent
    assert (request.channels, request.conversation_id) == ([], None)
    assert (request.type, request.priority) == (NotificationType.SUCCESS, 2)
    assert "The conversation these come from" not in last_await(writer).args[1]


def test_every_tell_outcome_exists_at_zero_before_the_first_one() -> None:
    """The failed-tell alert reads increase(); a series born on its first failure shows no increase."""
    with patch.object(metrics, "_TELL_TOTAL") as counter:
        create_tell_series()

    assert [c.args for c in counter.labels.call_args_list] == [(o.value,) for o in TellOutcome]


async def test_a_fixed_event_sends_its_fixed_text_and_never_calls_the_model(
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Founder: a fixed event is one well-written fixed message; a model call there only costs money."""
    writer = AsyncMock()
    monkeypatch.setattr(tell_writer, "ainvoke_structured", writer)

    await tell.write_and_send(
        Tell(
            id="tell-3",
            user_id=USER_ID,
            facts=(MemoriesAdded(learned_from=MemorySource.INBOX),),
            source=NotificationSourceEnum.BACKGROUND_JOB,
        )
    )

    writer.assert_not_awaited()
    [request] = sent
    assert request.message == "I picked up a few new things about you from your inbox."
