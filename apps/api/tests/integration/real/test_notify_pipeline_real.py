"""Everything GAIA tells a user on its own goes through one retry-safe pipeline, against real Mongo and Redis.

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

from app.agents.core.background.todo_run_delivery import FinishedTodoRun, finish_todo_run
from app.constants.chat import CONVERSATION_ENTRIES_COLLECTION
from app.constants.conversation import CONVERSATION_LIST_CHANGED_EVENT
from app.constants.notifications import ProactiveMessageClass
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.waits import wait_repository
from app.models.reminder_models import AgentType, ReminderModel, StaticReminderPayload
from app.models.scheduler_models import ScheduledTaskStatus
from app.models.todo_models import TodoDocument
from app.models.wait_models import WaitDocument, WaitKey, WaitUpdate
from app.models.workflow_models import TriggerType
from app.schemas.outbound import OutboundMessageEnvelope
from app.services.conversation.bot_wake import BotWakingFrames
from app.services.conversation.mongo_log import MongoConversationLog
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.services.conversation_service import get_or_create_todo_conversation
from app.services.hil.notify import notify_approval_pending, notify_question_pending
from app.services.hil.utils import GatedApproval, GatedCall
from app.services.integrations.integration_expiry import AccountExpired, announce_account_expiry
from app.services.platform_link_service import PlatformLinkService
from app.services.question_service import questions_sent_to
from app.services.workflow.notifications import WorkflowRunResult, notify_workflow_result
from app.tasks.reminder_tasks import _execute_static_reminder
from app.utils.artifact_utils import FILE_LINKS
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from shared.py.conversation_wire import ReplyOutcome
from tests.helpers import quiet_hours_excluding_now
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
            "app.services.notification.channels.push.httpx.AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(expo), **kw),
        ),
        patch("app.services.notification.channels.push.device_token_repository", tokens),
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
    """Install the real Mongo conversation log and the production bot wake; nothing a Notice appends runs a step."""
    install_runtime_ports(
        RuntimePorts(
            log=MongoConversationLog(conversation_log_repository, lambda: datetime.now(UTC)),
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
async def _users(mongo_db, real_redis, conversations_collection, arq_pool):
    oids = [LINKED_OID, UNLINKED_OID]
    await mongo_db["users"].delete_many({"_id": {"$in": oids}})
    await mongo_db["notifications"].delete_many({})
    await mongo_db["notifications"].create_index("id", unique=True)
    await mongo_db["bot_sessions"].delete_many({})
    await mongo_db["bot_sessions"].create_index("session_key", unique=True)
    await mongo_db["todos"].delete_many({"user_id": {"$in": [str(o) for o in oids]}})
    await mongo_db["users"].insert_many(
        [
            {
                "_id": oid,
                "email": f"notify-{oid}@gaia.local",
                "platform_links": {},
                # Delivery is asserted, so the run's hour must never fall inside the user's quiet hours.
                "quiet_hours": quiet_hours_excluding_now(),
            }
            for oid in oids
        ]
    )
    await PlatformLinkService.link_account(str(LINKED_OID), "telegram", TELEGRAM_USER_ID)
    yield
    await mongo_db["users"].delete_many({"_id": {"$in": oids}})
    await mongo_db["notifications"].delete_many({})
    await mongo_db["bot_sessions"].delete_many({})


async def _notifications(mongo_db, user_id: str) -> list[dict[str, object]]:
    return await mongo_db["notifications"].find({"user_id": user_id}).to_list(None)


async def _notices(mongo_db) -> list[_StoredNotice]:
    return await mongo_db[CONVERSATION_ENTRIES_COLLECTION].find({"kind": "notice"}).to_list(None)


def _reminder(user_id: str) -> ReminderModel:
    return ReminderModel(
        _id=str(ObjectId()),
        user_id=user_id,
        agent=AgentType.STATIC,
        payload=StaticReminderPayload(title="Stretch", body="Stand up for a minute").model_dump(),
        repeat=None,
        scheduled_at=datetime.now(UTC) + timedelta(hours=1),
        status=ScheduledTaskStatus.SCHEDULED,
        occurrence_count=0,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )


async def test_a_retried_reminder_sends_one_notification_one_bot_notice_and_no_push(
    mongo_db, delivered: Delivered
) -> None:
    reminder = _reminder(str(LINKED_OID))

    await _execute_static_reminder(reminder)
    await _execute_static_reminder(reminder)

    (stored,) = await _notifications(mongo_db, str(LINKED_OID))
    assert stored["status"] == "delivered"
    (notice,) = await _notices(mongo_db)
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
    # Only an approval wakes the phone (f399ea57e2).
    assert delivered.pushes == []
    assert delivered.socket_event_types() == ["notification.delivered"]


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_a_workflow_result_is_delivered_once_on_the_users_channel(
    mongo_db, delivered: Delivered, oid: ObjectId, bot_messages: int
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

    (stored,) = await _notifications(mongo_db, str(oid))
    assert stored["status"] == "delivered"
    assert [n["text"] for n in await _notices(mongo_db)] == ["Three meetings today."] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages
    assert len(delivered.socket_events) == 1


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_a_todo_run_result_is_delivered_once_on_the_users_channel(
    mongo_db, delivered: Delivered, oid: ObjectId, bot_messages: int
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
    await mongo_db["todos"].update_one(
        {"_id": ObjectId(todo.id)}, {"$set": {"activity_content": ""}}
    )
    await finish_todo_run(finished)

    (stored,) = await _notifications(mongo_db, str(oid))
    assert stored["status"] == "delivered"
    assert [n["text"] for n in await _notices(mongo_db)] == [
        "Fares to Lisbon dropped 12%."
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages


async def _telegram_chat_its_bot_follows(conversations_collection, conversation_id: str) -> None:
    await conversations_collection.insert_one(
        {"conversation_id": conversation_id, "user_id": str(LINKED_OID), "source": "telegram"}
    )
    await bot_session_repository.claim_session(
        session_key=f"telegram:{TELEGRAM_USER_ID}",
        platform="telegram",
        platform_user_id=TELEGRAM_USER_ID,
        channel_id=None,
        candidate_conversation_id=conversation_id,
        timestamp=datetime.now(UTC).isoformat(),
    )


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
    mongo_db, conversations_collection, delivered: Delivered
) -> None:
    await _telegram_chat_its_bot_follows(conversations_collection, "conv-9")
    for _ in range(2):
        await notify_approval_pending(_approval(str(LINKED_OID), "conv-9"))

    (push,) = delivered.pushes
    (message,) = push
    assert message["categoryId"] == "hil_approval"
    data = message["data"]
    assert isinstance(data, dict)
    assert data["approval_id"] == "approval-1"
    assert delivered.bot_messages == []
    assert await _notices(mongo_db) == []
    assert delivered.socket_events == []
    assert len(await _notifications(mongo_db, str(LINKED_OID))) == 1


@pytest.mark.parametrize(
    ("oid", "bot_messages"), [(LINKED_OID, 1), (UNLINKED_OID, 0)], ids=["chat-app", "app-only"]
)
async def test_an_approval_asked_in_a_todos_chat_reaches_the_chat_app_once_with_a_link_to_it(
    mongo_db, conversations_collection, delivered: Delivered, oid: ObjectId, bot_messages: int
) -> None:
    """Regression for bug 30: no bot follows a todo's own chat, so its approvals never reached Telegram."""
    todo_chat = await get_or_create_todo_conversation(str(oid), "todo-1", "Renew passport")

    # A replayed gate announces the same approval again.
    for _ in range(2):
        await notify_approval_pending(_approval(str(oid), todo_chat))

    assert [n["text"] for n in await _notices(mongo_db)] == [
        "**Want me to add “Renew passport” to your todos?**\n\n"
        f"[Approve or decline it in GAIA]({FILE_LINKS.conversation_page(todo_chat)})"
    ] * bot_messages
    assert [w["destination_id"] for w in delivered.bot_messages] == [
        TELEGRAM_USER_ID
    ] * bot_messages
    assert len(delivered.pushes) == 1
    assert len(await _notifications(mongo_db, str(oid))) == 1


QUESTION = "Share the Hospitality Program Tasks database with GAIA, or tell me which one to use?"


async def _asked(oid: ObjectId, conversation_id: str) -> WaitDocument:
    kept = await wait_repository.keep(
        WaitKey(
            user_id=str(oid),
            condition=WaitCondition.QUESTION_ANSWERED,
            subject_id=conversation_id,
            waiter=WaiterKind.TODO,
            waiter_id="todo-1",
        ),
        WaitUpdate(subject_name=QUESTION, stream_id=None),
    )
    assert kept is not None
    return kept


async def test_a_question_asked_in_a_todos_chat_reaches_the_chat_app_once_answerable_there(
    mongo_db, conversations_collection, delivered: Delivered
) -> None:
    """A run's question takes the approvals' path: no bot follows a todo's chat, so it goes to the user's chat app."""
    todo_chat = await get_or_create_todo_conversation(str(LINKED_OID), "todo-1", "Sync Notion")
    asked = await _asked(LINKED_OID, todo_chat)

    # A run resumed after a crash replays the same ask call.
    for _ in range(2):
        await notify_question_pending(asked)
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))

    link = f"[Open the chat]({FILE_LINKS.conversation_page(todo_chat)})"
    assert [n["text"] for n in await _notices(mongo_db)] == [
        f"One thing needs you:\n\n**{QUESTION}**\n{link}"
    ]
    assert [w["destination_id"] for w in delivered.bot_messages] == [TELEGRAM_USER_ID]
    # A reply in that Telegram chat answers it.
    assert [q.id for q in await questions_sent_to(str(LINKED_OID), f"telegram:{LINKED_OID}")] == [
        asked.id
    ]
    assert delivered.pushes == []


async def test_a_question_for_a_user_with_no_chat_app_reaches_the_app_with_a_link_to_it(
    mongo_db, conversations_collection, delivered: Delivered
) -> None:
    todo_chat = await get_or_create_todo_conversation(str(UNLINKED_OID), "todo-1", "Sync Notion")
    asked = await _asked(UNLINKED_OID, todo_chat)

    await notify_question_pending(asked)
    await deliver_ask_batch({"job_id": "test-batch"}, str(UNLINKED_OID))

    assert delivered.bot_messages == []
    (open_question,) = await wait_repository.find_open(
        str(UNLINKED_OID), WaitCondition.QUESTION_ANSWERED
    )
    assert open_question.reply_to is None
    # The phone's push is an approval's alone: its buttons approve or decline.
    assert delivered.pushes == []
    (stored,) = await _notifications(mongo_db, str(UNLINKED_OID))
    assert QUESTION in str(stored)


async def test_a_question_in_a_chat_its_bot_follows_sends_nothing_more(
    mongo_db, conversations_collection, delivered: Delivered
) -> None:
    """The reply that asks it is already in the user's Telegram chat."""
    await _telegram_chat_its_bot_follows(conversations_collection, "conv-9")

    await notify_question_pending(await _asked(LINKED_OID, "conv-9"))
    await deliver_ask_batch({"job_id": "test-batch"}, str(LINKED_OID))

    assert delivered.bot_messages == []
    assert delivered.pushes == []
    assert await _notifications(mongo_db, str(LINKED_OID)) == []


async def test_an_integration_expiry_raises_one_notification(
    mongo_db, delivered: Delivered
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

    (stored,) = await _notifications(mongo_db, str(LINKED_OID))
    request = stored["original_request"]
    assert isinstance(request, dict)
    assert request["source"] == "integration_expired"
    assert delivered.bot_messages == []
    assert len(delivered.socket_events) == 1
