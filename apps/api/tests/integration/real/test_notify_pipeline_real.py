"""Everything GAIA tells a user on its own goes through one retry-safe pipeline, against real Postgres and Redis.

The seams are the transports: the RabbitMQ publisher, Expo's HTTP endpoint, the
device-token store and the websocket. Routing, the notification record, the
per-channel claims, the bot DM session and its conversation log are real.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
from typing import TypedDict
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.background.todo_run_delivery import FinishedTodoRun, finish_todo_run
from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.constants.notifications import ProactiveMessageClass
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.notifications import notification_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import TodoReportForm
from app.models.conversation_models import ConversationDocument
from app.models.notification.notification_models import (
    NotificationRecord,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.reminder_models import AgentType, ReminderModel, StaticReminderPayload
from app.models.scheduler_models import ScheduledTaskStatus
from app.models.todo_models import TodoDocument, TodoUpdate
from app.models.user_models import UserDocument
from app.models.workflow_models import TriggerType
from app.schemas.outbound import OutboundMessageEnvelope
from app.services.conversation.bot_wake import BotWakingFrames
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation_service import get_or_create_todo_conversation
from app.services.hil.notify import notify_approval_pending
from app.services.hil.utils import GatedApproval, GatedCall
from app.services.integrations.integration_expiry import AccountExpired, announce_account_expiry
from app.services.platform_link_service import PlatformLinkService
from app.services.workflow.notifications import WorkflowRunResult, notify_workflow_result
from app.tasks.reminder_tasks import _execute_static_reminder
from app.utils.artifact_utils import FILE_LINKS
from shared.py.conversation_wire import ReplyOutcome
from tests.helpers import delete_bot_sessions, quiet_hours_excluding_now
from tests.unit.services.conversation.runtime_doubles import (
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

pytestmark = pytest.mark.service

LINKED_OID = ObjectId("6acc0dac0cc0a00000000201")
UNLINKED_OID = ObjectId("6acc0dac0cc0a00000000202")
TELEGRAM_USER_ID = "tg-notify-1"
DEVICE_TOKEN = "ExponentPushToken[notify-pipeline]"


@dataclass
class Delivered:
    """What reached the user, per transport."""

    bot_messages: list[dict[str, object]] = field(default_factory=list)
    pushes: list[list[dict[str, object]]] = field(default_factory=list)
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


@pytest.fixture
def delivered() -> Iterator[Delivered]:
    seen = Delivered()

    async def publish_outbound(queue: str, body: bytes, expiration: int) -> None:
        seen.bot_messages.append(json.loads(body))

    def expo(request: httpx.Request) -> httpx.Response:
        seen.pushes.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"status": "ok"}]})

    real_client = httpx.AsyncClient
    tokens = MagicMock()
    tokens.list_active_tokens = AsyncMock(return_value=[DEVICE_TOKEN])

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
            "app.utils.notification.channels.push.httpx.AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(expo), **kw),
        ),
        patch("app.utils.notification.channels.push.device_token_repository", tokens),
        patch(
            "app.utils.notification.orchestrator.websocket_manager.broadcast_to_user",
            broadcast,
        ),
    ):
        yield seen


async def _no_tick() -> None:
    return None


@pytest.fixture(autouse=True)
def _runtime() -> None:
    """Install the real Mongo conversation log and the production bot wake; nothing a Notice appends runs a step."""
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
async def _users(real_redis, conversations_collection, arq_pool):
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
                "SELECT conversation_id, seq, text FROM conversation_entries"
                " WHERE kind = 'notice' AND user_id = ANY(:users) ORDER BY at, seq"
            ),
            {"users": [str(LINKED_OID), str(UNLINKED_OID)]},
        )
        return [
            _StoredNotice(conversation_id=row.conversation_id, seq=row.seq, text=row.text)
            for row in found
        ]


def _reminder(user_id: str) -> ReminderModel:
    return ReminderModel(
        _id=str(ObjectId()),
        user_id=user_id,
        agent=AgentType.STATIC,
        payload=StaticReminderPayload(title="Stretch", body="Stand up for a minute"),
        repeat=None,
        scheduled_at=datetime.now(UTC) + timedelta(hours=1),
        status=ScheduledTaskStatus.SCHEDULED,
        occurrence_count=0,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


async def test_a_retried_reminder_sends_one_notification_one_bot_notice_and_no_push(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    reminder = _reminder(str(LINKED_OID))

    await _execute_static_reminder(reminder)
    await _execute_static_reminder(reminder)

    (stored,) = await _notifications(str(LINKED_OID))
    assert stored.status == NotificationStatus.DELIVERED
    (notice,) = await _notices(pg_engine)
    assert notice["text"] == "**Stretch**\nStand up for a minute"
    # The bot hears it as one wake to follow the DM, where its follower renders the notice.
    (wake,) = delivered.bot_messages
    envelope = OutboundMessageEnvelope.model_validate(wake)
    assert envelope.destination_id == TELEGRAM_USER_ID
    assert envelope.follow is not None
    assert envelope.follow.conversation_id == notice["conversation_id"]
    notice_seq = notice["seq"]
    assert isinstance(notice_seq, int)
    assert envelope.follow.after_seq == notice_seq - 1
    # Only an approval wakes the phone (f399ea57e2).
    assert delivered.pushes == []
    assert delivered.socket_event_types() == ["notification.delivered"]


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_a_workflow_result_is_delivered_once_on_the_users_channel(
    pg_engine: AsyncEngine, delivered: Delivered, oid: ObjectId, bot_messages: int
) -> None:
    for _ in range(2):
        await notify_workflow_result(
            workflow_id="wf-1",
            workflow_title="Morning brief",
            user_id=str(oid),
            run=WorkflowRunResult(
                execution_id="exec-1",
                conversation_id="wf-conv-1",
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
    pg_engine: AsyncEngine, delivered: Delivered, oid: ObjectId, bot_messages: int
) -> None:
    todo = await todo_repository.create(TodoDocument(user_id=str(oid), title="Watch flight prices"))
    finished = FinishedTodoRun(
        run_id="run-1",
        todo_id=todo.id or "",
        user_id=str(oid),
        conversation_id="todo-conv-1",
        trigger_type=TriggerType.SCHEDULE,
        report_form=TodoReportForm.WRITE_UP,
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


def _approval(user_id: str, conversation_id: str) -> GatedApproval:
    return GatedApproval(
        approval_id="approval-1",
        stream_id="stream-1",
        user_id=user_id,
        conversation_id=conversation_id,
        tool_call=GatedCall(name="create_todo", id="call-1", args={"title": "Renew passport"}),
        summary="Add “Renew passport” to your todos",
        question="Want me to add “Renew passport” to your todos?",
        integration_name=None,
    )


async def test_an_approval_in_a_chat_app_conversation_pushes_once_and_leaves_the_prompt_to_its_bot(
    pg_engine: AsyncEngine, delivered: Delivered
) -> None:
    conversation_id = f"conv-{ObjectId()}"
    await conversation_repository.create(
        ConversationDocument(
            conversation_id=conversation_id,
            user_id=str(LINKED_OID),
            source=ConversationSource.TELEGRAM,
        )
    )
    for _ in range(2):
        await notify_approval_pending(_approval(str(LINKED_OID), conversation_id))

    (push,) = delivered.pushes
    (message,) = push
    assert message["categoryId"] == "hil_approval"
    data = message["data"]
    assert isinstance(data, dict)
    assert data["approval_id"] == "approval-1"
    assert delivered.bot_messages == []
    assert await _notices(pg_engine) == []
    assert delivered.socket_events == []
    assert len(await _notifications(str(LINKED_OID))) == 1


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_an_approval_asked_in_a_todos_chat_reaches_the_chat_app_once_with_a_link_to_it(
    pg_engine: AsyncEngine, delivered: Delivered, oid: ObjectId, bot_messages: int
) -> None:
    """Regression for bug 30: no bot follows a todo's own chat, so its approvals never reached Telegram."""
    todo = await todo_repository.create(TodoDocument(user_id=str(oid), title="Renew passport"))
    todo_chat = await get_or_create_todo_conversation(str(oid), todo.id or "", "Renew passport")

    # A replayed gate announces the same approval again.
    for _ in range(2):
        await notify_approval_pending(_approval(str(oid), todo_chat))

    assert [n["text"] for n in await _notices(pg_engine)] == [
        "**Want me to add “Renew passport” to your todos?**\n\n"
        f"[Approve or decline it in GAIA]({FILE_LINKS.conversation_page(todo_chat)})"
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages
    assert len(delivered.pushes) == 1
    assert len(await _notifications(str(oid))) == 1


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
    assert delivered.bot_messages == []
    assert len(delivered.socket_events) == 1
