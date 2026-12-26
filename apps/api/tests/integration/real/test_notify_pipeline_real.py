"""Everything GAIA tells a user on its own goes through one retry-safe pipeline, against real Postgres and Redis.

The seams are the transports: the RabbitMQ publisher, Expo's HTTP endpoint and the
websocket. Routing, the notification record, the
per-channel claims, the bot DM session and its conversation log are real.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
from typing import TypedDict
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.background.todo_run_delivery import FinishedTodoRun, finish_todo_run
from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.constants.notifications import ProactiveMessageClass
from app.constants.waits import WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.mobile_devices import mobile_devices_repository
from app.db.repositories.notifications import notification_repository
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.db.repositories.waits import wait_repository
from app.db.repositories.workflows import workflow_repository
from app.models.chat_models import ConversationSource, SystemPurpose
from app.models.conversation_models import ConversationDocument
from app.models.device_token_models import PlatformType
from app.models.hil_models import ApprovalDescription, ApprovalProposal
from app.models.mobile_device_models import MobileDeviceLink
from app.models.notification.notification_models import (
    NotificationRecord,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.push_models import PushMessage, ReplyRing
from app.models.reminder_models import ReminderDocument, StaticReminderPayload
from app.models.scheduler_models import ScheduledTaskStatus
from app.models.tell_models import Tell, WrittenTell
from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.user_models import UserDocument
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.schemas.outbound import OutboundMessageEnvelope
from app.services.conversation import tell, tell_writer
from app.services.conversation.bot_wake import BotWakingFrames
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation_service import get_or_create_todo_conversation
from app.services.delivery.chat_channel import phones_in_reach
from app.services.hil import notify
from app.services.hil.notify import notify_approval_pending, notify_question_pending
from app.services.hil.utils import GatedApproval, GatedCall
from app.services.integrations import integration_expiry
from app.services.integrations.integration_expiry import AccountExpired, announce_account_expiry
from app.services.platform_link_service import PlatformLinkService
from app.services.question_service import questions_sent_to
from app.services.workflow.notifications import WorkflowRunResult, notify_workflow_result
from app.tasks.reminder_tasks import _deliver_reminder
from app.utils.artifact_utils import FILE_LINKS
from app.workers.tasks import ask_batch_tasks
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from app.workers.tasks.push_tasks import send_push
from app.workers.tasks.ring_tasks import ring_for_reply
from shared.py.conversation_wire import ReplyOutcome
from shared.py.ids import new_object_id
from tests.helpers import at, delete_bot_sessions, quiet_hours_excluding_now
from tests.unit.services.conversation.log_helpers import opened, settled, user
from tests.unit.services.conversation.runtime_doubles import (
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

pytestmark = pytest.mark.service

LINKED_OID = "6acc0dac0cc0a00000000201"
UNLINKED_OID = "6acc0dac0cc0a00000000202"
TELEGRAM_USER_ID = "tg-notify-1"
IMESSAGE_USER_ID = "+15550100"
DEVICE_TOKEN = "ExponentPushToken[notify-pipeline]"


@dataclass
class Delivered:
    """What reached the user, per transport."""

    bot_messages: list[dict[str, object]] = field(default_factory=list)
    pushes: list[list[dict[str, object]]] = field(default_factory=list)
    #: What Expo says of each push.
    expo_answer: dict[str, object] = field(
        default_factory=lambda: {"status": "ok", "id": "ticket-1"}
    )
    socket_events: list[dict[str, object]] = field(default_factory=list)
    # Conversation-list pushes ride the same socket but belong to the log, not the notification.
    list_pushes: list[dict[str, object]] = field(default_factory=list)

    def socket_event_types(self) -> list[str]:
        """Return the type of every socket event, sorted."""
        types: list[str] = []
        for event in self.socket_events:
            event_type = event["type"]
            assert isinstance(event_type, str)
            types.append(event_type)
        return sorted(types)


class _StoredNotice(TypedDict):
    conversation_id: str
    seq: int
    text: str
    links: list[dict[str, str]]


@pytest.fixture
def delivered() -> Iterator[Delivered]:
    seen = Delivered()

    async def publish_outbound(queue: str, body: bytes, expiration: int) -> None:
        seen.bot_messages.append(json.loads(body))

    def expo(request: httpx.Request) -> httpx.Response:
        seen.pushes.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [seen.expo_answer]})

    async def send_now(_pool: object, _task: str, message: PushMessage, **_options: object) -> None:
        await send_push({"job_try": 1}, message)

    real_client = httpx.AsyncClient

    async def broadcast(user_id: str, message: dict[str, object]) -> None:
        if message["type"] == CONVERSATION_LIST_CHANGED_EVENT:
            seen.list_pushes.append(message)
        else:
            seen.socket_events.append(message)

    with (
        patch(
            "app.services.outbound_delivery.get_rabbitmq_publisher",
            AsyncMock(return_value=MagicMock(publish_outbound=publish_outbound)),
        ),
        patch(
            "app.services.notification.expo_push.httpx.AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(expo), **kw),
        ),
        patch("app.services.notification.push_manner.enqueue_worker_job", send_now),
        patch(
            "app.services.notification.orchestrator.websocket_manager.broadcast_to_user",
            broadcast,
        ),
    ):
        yield seen


async def _no_tick() -> None:
    return None


@pytest.fixture(autouse=True)
def _runtime() -> None:
    """Install the real Postgres conversation log and the production bot wake; nothing a Notice appends runs a step."""
    install_runtime_ports(
        RuntimePorts(
            log=ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC)),
            runner=ScriptedRunner(TickGate()),
            frames=BotWakingFrames(RecordingFrames()),
            effects=RecordingEffects(),
            approvals=ScriptedApprovals(),
            analytics=RecordingAnalytics(),
            clock=lambda: datetime.now(UTC),
            tick=_no_tick,
            links=FILE_LINKS,
        )
    )


@pytest.fixture(autouse=True)
async def _users(real_redis, conversation_owners, arq_pool):
    user_ids = [str(oid) for oid in (LINKED_OID, UNLINKED_OID)]
    for user_id in user_ids:
        await user_repository.delete(user_id)
    await delete_bot_sessions(TELEGRAM_USER_ID)
    for user_id in user_ids:
        await user_repository.create(
            UserDocument(
                id=user_id,
                email=f"notify-{user_id}@gaia.local",
                # Delivery is asserted, so the run's hour must never fall inside the user's quiet hours.
                quiet_hours=quiet_hours_excluding_now(),
            )
        )
    await PlatformLinkService.link_account(str(LINKED_OID), "telegram", TELEGRAM_USER_ID)
    yield
    for user_id in user_ids:
        await user_repository.delete(user_id)
    await delete_bot_sessions(TELEGRAM_USER_ID)


async def _notifications(user_id: str) -> list[NotificationRecord]:
    return await notification_repository.list_for_user(user_id)


async def _notices(engine: AsyncEngine) -> list[_StoredNotice]:
    """Return the notices logged for this file's users, in commit order."""
    async with engine.connect() as connection:
        found = await connection.execute(
            text(
                "SELECT conversation_id, seq, text,"
                " coalesce(body -> 'links', '[]'::jsonb) AS links FROM conversation_entries"
                " WHERE kind = 'notice' AND user_id = ANY(:users) ORDER BY at, seq"
            ),
            {"users": [str(LINKED_OID), str(UNLINKED_OID)]},
        )
        return [
            _StoredNotice(
                conversation_id=row.conversation_id, seq=row.seq, text=row.text, links=row.links
            )
            for row in found
        ]


async def _stored_reminder(
    user_id: str, source_conversation_id: str | None = None
) -> ReminderDocument:
    return await reminder_repository.create(
        ReminderDocument(
            id=new_object_id(),
            user_id=user_id,
            source_conversation_id=source_conversation_id,
            payload=StaticReminderPayload(title="Stretch", body="Stand up for a minute"),
            repeat=None,
            scheduled_at=datetime.now(UTC) + timedelta(hours=1),
            status=ScheduledTaskStatus.SCHEDULED,
            occurrence_count=0,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
    )


async def test_a_retried_reminder_sends_one_notification_one_bot_notice_and_no_push(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    reminder = await _stored_reminder(str(LINKED_OID))

    await _deliver_reminder(reminder)
    await _deliver_reminder(reminder)

    (stored,) = await _notifications(str(LINKED_OID))
    assert stored.status == NotificationStatus.DELIVERED
    (notice,) = await _notices(pg_engine)
    # The user's own words, as they wrote them: no bold title, no model in between.
    assert notice["text"] == "Stretch\nStand up for a minute"
    # The bot hears it as one wake to follow the DM, where its follower renders the notice.
    (wake,) = delivered.bot_messages
    envelope = OutboundMessageEnvelope.model_validate(wake)
    assert envelope.destination_id == TELEGRAM_USER_ID
    assert envelope.follow is not None
    assert envelope.follow.conversation_id == notice["conversation_id"]
    notice_seq = notice["seq"]
    assert isinstance(notice_seq, int)
    assert envelope.follow.after_seq == notice_seq - 1
    # No phone of theirs has notifications on.
    assert delivered.pushes == []
    assert delivered.socket_event_types() == ["notification.delivered"]


async def _turn_on_phone(user_id: str) -> None:
    """Link a phone and register it for pushes, as the app does on sign-in and once its user allows notifications."""
    await mobile_devices_repository.record_link(
        MobileDeviceLink(
            user_id=user_id, device_id="install-1", name="Test iPhone", token_hash=f"hash-{user_id}"
        )
    )
    await device_token_repository.register(
        user_id=user_id, token=DEVICE_TOKEN, platform=PlatformType.IOS, device_id="install-1"
    )


async def test_a_retried_reminder_reaches_the_phone_once_and_no_chat_app(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    """Telegram is linked too: the same news never arrives in both."""
    await _turn_on_phone(LINKED_OID)
    reminder = await _stored_reminder(LINKED_OID)

    await _deliver_reminder(reminder)
    await _deliver_reminder(reminder)

    ((message,),) = delivered.pushes
    assert (message["to"], message["title"], message["body"]) == (
        DEVICE_TOKEN,
        "Stretch",
        "Stand up for a minute",
    )
    assert message["interruptionLevel"] == "time-sensitive"
    assert delivered.bot_messages == []
    # Kept in full in the phone's own chat, which a tap opens.
    (notice,) = await _notices(pg_engine)
    assert notice["text"] == "Stretch\nStand up for a minute"
    chat = await conversation_repository.find_system_conversation(
        LINKED_OID, SystemPurpose.FROM_GAIA
    )
    assert chat is not None
    assert (chat.conversation_id, chat.is_unread) == (notice["conversation_id"], True)
    data = message["data"]
    assert isinstance(data, dict)
    assert at(data, "conversation_id") == chat.conversation_id


async def test_a_phone_that_only_the_old_app_registered_leaves_the_news_in_the_chat_app(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    """The app before the rebuild registered for approvals alone, and under the phone's name."""
    await device_token_repository.register(
        user_id=LINKED_OID, token=DEVICE_TOKEN, platform=PlatformType.IOS, device_id="My iPhone"
    )

    await _deliver_reminder(await _stored_reminder(LINKED_OID))

    assert [sent["destination_id"] for sent in delivered.bot_messages] == [TELEGRAM_USER_ID]
    assert delivered.pushes == []


async def test_a_second_reminder_joins_the_phones_chat_instead_of_opening_another(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    await _turn_on_phone(LINKED_OID)

    await _deliver_reminder(await _stored_reminder(LINKED_OID))
    await _deliver_reminder(await _stored_reminder(LINKED_OID))

    first, second = await _notices(pg_engine)
    assert first["conversation_id"] == second["conversation_id"]


async def test_a_reminder_for_a_phone_that_uninstalled_the_app_goes_to_the_chat_app(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    await _turn_on_phone(LINKED_OID)
    delivered.expo_answer = {
        "status": "error",
        "message": "gone",
        "details": {"error": "DeviceNotRegistered"},
    }

    await _deliver_reminder(await _stored_reminder(LINKED_OID))

    (wake,) = delivered.bot_messages
    assert OutboundMessageEnvelope.model_validate(wake).destination_id == TELEGRAM_USER_ID
    assert await phones_in_reach(LINKED_OID) == []
    assert len(await _notifications(LINKED_OID)) == 1


async def test_a_reminder_set_in_telegram_reaches_the_users_first_chat_app_only(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    """Founder report 2026-12-14: iMessage first in the chat priority, yet reminders arrived on Telegram too."""
    await PlatformLinkService.link_account(str(LINKED_OID), "imessage", IMESSAGE_USER_ID)
    await user_repository.set_chat_channel_priority(str(LINKED_OID), ["imessage", "telegram"])
    conversation_id = f"conv-{new_object_id()}"
    await _telegram_chat_its_bot_follows(conversation_id)
    reminder = await _stored_reminder(str(LINKED_OID), conversation_id)

    await _deliver_reminder(reminder)

    (wake,) = delivered.bot_messages
    assert OutboundMessageEnvelope.model_validate(wake).destination_id == IMESSAGE_USER_ID
    assert conversation_id not in [n["conversation_id"] for n in await _notices(pg_engine)]


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_a_workflow_result_is_delivered_once_on_the_users_channel(
    pg_engine: AsyncEngine, delivered: Delivered, oid: str, bot_messages: int
) -> None:
    workflow = await workflow_repository.create(
        WorkflowDocument(
            user_id=str(oid),
            title="Morning brief",
            prompt="Summarise the day",
            steps=[],
            delivery=WorkflowDelivery.NOW,
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
        )
    )
    run_conversation = f"conv-{new_object_id()}"
    await conversation_repository.create(
        ConversationDocument(
            conversation_id=run_conversation,
            user_id=str(oid),
            source=ConversationSource.WORKFLOW_SYSTEM,
        )
    )
    for _ in range(2):
        await notify_workflow_result(
            workflow_id=workflow.id,
            workflow_title="Morning brief",
            user_id=str(oid),
            run=WorkflowRunResult(
                execution_id="exec-1",
                conversation_id=run_conversation,
                text="Three meetings today.",
                message_class=ProactiveMessageClass.ROUTINE,
            ),
        )

    (stored,) = await _notifications(str(oid))
    assert stored.status == NotificationStatus.DELIVERED
    assert [n["text"] for n in await _notices(pg_engine)] == [
        "Three meetings today."
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages
    assert len(delivered.socket_events) == 1


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_a_todo_run_result_is_delivered_once_on_the_users_channel(
    pg_engine: AsyncEngine, delivered: Delivered, oid: str, bot_messages: int
) -> None:
    todo = await todo_repository.create(TodoDocument(user_id=str(oid), title="Watch flight prices"))
    finished = FinishedTodoRun(
        run_id="run-1",
        todo_id=todo.id or "",
        user_id=str(oid),
        conversation_id="todo-conv-1",
        trigger_type=TriggerType.SCHEDULE,
        result_text="Fares dropped 12%.",
        write_up="Fares to Lisbon dropped 12%.",
        reply=ReplyOutcome.ANSWERED,
    )
    # A crash after the send and before the finish entry: the durable job runs it again.
    await finish_todo_run(finished)
    await todo_repository.update(
        todo.id or "", user_id=str(oid), update=TodoUpdate(activity_content="")
    )
    await finish_todo_run(finished)

    (stored,) = await _notifications(str(oid))
    assert stored.status == NotificationStatus.DELIVERED
    assert [n["text"] for n in await _notices(pg_engine)] == [
        "Fares to Lisbon dropped 12%."
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages


async def _telegram_chat_its_bot_follows(conversation_id: str) -> None:
    await conversation_repository.create(
        ConversationDocument(
            conversation_id=conversation_id,
            user_id=str(LINKED_OID),
            source=ConversationSource.TELEGRAM,
        )
    )
    await bot_session_repository.claim_session(
        session_key=f"telegram:{TELEGRAM_USER_ID}",
        platform="telegram",
        platform_user_id=TELEGRAM_USER_ID,
        channel_id=None,
        candidate_conversation_id=conversation_id,
    )


WRITTEN = WrittenTell(title="Written by the model", message="Written by the model")


@pytest.fixture
def told_now(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run each tell's job inline, the model scripted at its boundary, so the real pipeline delivers it."""

    async def tell_now(told: Tell) -> None:
        with patch.object(tell_writer, "ainvoke_structured", AsyncMock(return_value=WRITTEN)):
            await tell.write_and_send(told)

    monkeypatch.setattr(notify, "tell_user", tell_now)
    monkeypatch.setattr(ask_batch_tasks, "tell_user", tell_now)
    monkeypatch.setattr(integration_expiry, "tell_user", tell_now)


async def _approval(user_id: str, conversation_id: str) -> GatedApproval:
    """Register the approval in the ledger, as the gate does before it notifies."""
    approval_id = await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=conversation_id,
            user_id=user_id,
            fingerprint="create_todo:renew-passport",
            tool_name="create_todo",
        ),
        new_approval_id(),
    )
    return GatedApproval(
        approval_id=approval_id,
        stream_id="stream-1",
        user_id=user_id,
        conversation_id=conversation_id,
        tool_call=GatedCall(name="create_todo", id="call-1", args={"title": "Renew passport"}),
        summary="Add “Renew passport” to your todos",
        description=ApprovalDescription(
            action="Add a todo", headline="Add “Renew passport” to your todos", details=[]
        ),
        integration_name=None,
    )


@pytest.mark.usefixtures("told_now")
async def test_an_approval_a_bot_already_asks_in_its_chat_wakes_no_phone(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    await _turn_on_phone(LINKED_OID)
    conversation_id = f"conv-{new_object_id()}"
    await _telegram_chat_its_bot_follows(conversation_id)
    approval = await _approval(str(LINKED_OID), conversation_id)
    for _ in range(2):
        await notify_approval_pending(approval)

    assert delivered.pushes == []
    assert delivered.bot_messages == []
    assert await _notices(pg_engine) == []
    assert await _notifications(str(LINKED_OID)) == []


async def test_a_reply_to_a_phone_rings_it_until_the_chat_is_read_on_any_device(
    delivered: Delivered,
) -> None:
    await _turn_on_phone(LINKED_OID)
    chat = ConversationDocument(
        conversation_id=f"conv-{new_object_id()}",
        user_id=LINKED_OID,
        description="Lisbon trip",
        source=ConversationSource.MOBILE,
    )
    await conversation_repository.create(chat)
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
    asked = user("m1", surface=ConversationSource.MOBILE)
    said = opened("o1").model_copy(update={"text": "Fares **dropped** 12%."})
    for entry in (asked, said, settled("s1", ["m1"], through=1)):
        await log.append(chat.conversation_id, LINKED_OID, entry)
    ring = ReplyRing(
        conversation_id=chat.conversation_id,
        user_id=LINKED_OID,
        reply_id="r1",
        answers_phone=True,
        failed=False,
    )

    assert await ring_for_reply({}, ring) == "rung"
    await conversation_repository.mark_read(chat.conversation_id, user_id=LINKED_OID)
    assert await ring_for_reply({}, ring) == "read"

    ((message,),) = delivered.pushes
    assert (message["title"], message["body"], message["badge"]) == (
        "Lisbon trip",
        "Fares dropped 12%.",
        1,
    )
    assert message["collapseId"] == chat.conversation_id


@pytest.mark.usefixtures("told_now")
async def test_an_approval_of_background_work_reaches_the_phone_alone_and_opens_the_chat_that_asks(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    await _turn_on_phone(LINKED_OID)
    todo = await todo_repository.create(TodoDocument(user_id=LINKED_OID, title="Renew passport"))
    todo_chat = await get_or_create_todo_conversation(LINKED_OID, todo.id or "", "Renew passport")
    approval = await _approval(LINKED_OID, todo_chat)

    for _ in range(2):
        await notify_approval_pending(approval)

    ((message,),) = delivered.pushes
    assert message["categoryId"] == "approval"
    data = message["data"]
    assert isinstance(data, dict)
    assert (at(data, "approval_id"), at(data, "conversation_id")) == (
        approval.approval_id,
        todo_chat,
    )
    assert delivered.bot_messages == []
    assert await _notices(pg_engine) == []


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
@pytest.mark.usefixtures("told_now")
async def test_an_approval_asked_in_a_todos_chat_reaches_the_chat_app_once_with_no_link(
    pg_engine: AsyncEngine, delivered: Delivered, oid: str, bot_messages: int
) -> None:
    """Regression for bug 30: no bot follows a todo's own chat, so its approvals never reached Telegram."""
    todo = await todo_repository.create(TodoDocument(user_id=str(oid), title="Renew passport"))
    todo_chat = await get_or_create_todo_conversation(str(oid), todo.id or "", "Renew passport")

    # A replayed gate announces the same approval again.
    approval = await _approval(str(oid), todo_chat)
    for _ in range(2):
        await notify_approval_pending(approval)

    # The chat app gets the model's message alone: a reply there decides it, so no button.
    assert [(n["text"], n["links"]) for n in await _notices(pg_engine)] == [
        ("Written by the model", [])
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages
    assert delivered.pushes == []
    assert len(await _notifications(str(oid))) == 1


QUESTION = "Share the Hospitality Program Tasks database with GAIA, or tell me which one to use?"


async def _asked(oid: str, conversation_id: str, todo_id: str) -> WaitDocument:
    kept = await wait_repository.keep(
        WaitKey(
            user_id=str(oid),
            condition=WaitCondition.QUESTION_ANSWERED,
            subject_id=conversation_id,
            waiter=WaiterKind.TODO,
            waiter_id=todo_id,
        ),
        WaitUpdate(subject_name=QUESTION, stream_id=None),
    )
    assert kept is not None
    return kept


@pytest.mark.usefixtures("told_now")
async def test_a_question_asked_in_a_todos_chat_reaches_the_chat_app_once_answerable_there(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    """A run's question takes the approvals' path: no bot follows a todo's chat, so it goes to the user's chat app."""
    todo = await todo_repository.create(TodoDocument(user_id=str(LINKED_OID), title="Sync Notion"))
    todo_chat = await get_or_create_todo_conversation(str(LINKED_OID), todo.id or "", "Sync Notion")
    asked = await _asked(LINKED_OID, todo_chat, todo.id or "")

    # A run resumed after a crash replays the same ask call; the user's asks go out as one batch.
    for _ in range(2):
        await notify_question_pending(asked)
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))

    # The model's words alone: a reply in that chat answers it, so there is no link.
    assert [n["text"] for n in await _notices(pg_engine)] == ["Written by the model"]
    assert [w["destination_id"] for w in delivered.bot_messages] == [TELEGRAM_USER_ID]
    # A reply in that Telegram chat answers it.
    assert [q.id for q in await questions_sent_to(str(LINKED_OID), f"telegram:{LINKED_OID}")] == [
        asked.id
    ]
    assert delivered.pushes == []


@pytest.mark.usefixtures("told_now")
async def test_a_question_for_a_user_with_no_chat_app_reaches_the_app(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    todo = await todo_repository.create(
        TodoDocument(user_id=str(UNLINKED_OID), title="Sync Notion")
    )
    todo_chat = await get_or_create_todo_conversation(
        str(UNLINKED_OID), todo.id or "", "Sync Notion"
    )
    asked = await _asked(UNLINKED_OID, todo_chat, todo.id or "")

    await notify_question_pending(asked)
    await deliver_ask_batch({"job_id": "test-batch"}, str(UNLINKED_OID))

    assert delivered.bot_messages == []
    (open_question,) = await wait_repository.find_open(
        str(UNLINKED_OID), WaitCondition.QUESTION_ANSWERED
    )
    assert open_question.reply_to is None
    # The phone's push is an approval's alone: its buttons approve or decline.
    assert delivered.pushes == []
    (stored,) = await _notifications(str(UNLINKED_OID))
    assert stored.original_request.content.body == "Written by the model"


async def test_a_question_in_a_chat_its_bot_follows_sends_nothing_more(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    """The reply that asks it is already in the user's Telegram chat."""
    todo = await todo_repository.create(TodoDocument(user_id=str(LINKED_OID), title="Sync Notion"))
    await _telegram_chat_its_bot_follows("conv-9")

    await notify_question_pending(await _asked(LINKED_OID, "conv-9", todo.id or ""))
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))

    assert delivered.bot_messages == []
    assert delivered.pushes == []
    assert await _notifications(str(LINKED_OID)) == []


@pytest.mark.usefixtures("told_now")
async def test_an_integration_expiry_raises_one_notification(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    account = MagicMock(id="acct-1", display_name="work")
    expired = AccountExpired(
        account=account, account_count=1, was_primary=True, integration_expired=True
    )
    with patch(
        "app.services.integrations.user_integration_status.websocket_manager",
        MagicMock(announce=AsyncMock()),
    ):
        for _ in range(2):
            await announce_account_expiry(str(LINKED_OID), "gmail", expired, [], None)

    (stored,) = await _notifications(str(LINKED_OID))
    assert stored.original_request.source == NotificationSourceEnum.INTEGRATION_EXPIRED
    # Founder: a lost sign-in reached only the in-app inbox; it reaches the chat app too, once.
    (wake,) = delivered.bot_messages
    assert OutboundMessageEnvelope.model_validate(wake).destination_id == TELEGRAM_USER_ID
    (notice,) = await _notices(pg_engine)
    assert notice["text"] == "I've lost access to your Gmail account until you reconnect."
    assert len(delivered.socket_events) == 1
