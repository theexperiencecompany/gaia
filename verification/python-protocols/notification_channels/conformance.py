"""Replay the notification-channels model's behaviours on the real NotificationOrchestrator.notify.

Real: notify, _claim, _record_outcomes, _settle, _deliver_via_channel and @unit_of_work (it opens
no connection until a statement runs, and none does). Stood in, each parking at a gate where the
model steps: the repository's insert_if_absent (the claim transaction), the first write of the
record transaction, the chat adapter's deliver, and the websocket broadcast. The repository
stand-in copies the rules of the SQL (the first claim of a channel wins), so this does not prove
the unique index; contracts/postgres/test_notifications_repository.py covers that.
"""

from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

from harness.interleave import ConformanceError, Scheduler, current_actor, follow
from harness.traces import Behaviour, Step

from app.constants.notifications import NotificationChannel, NotificationKind
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
)
from app.services.notification.orchestrator import NotificationOrchestrator

MODULE = "app.services.notification.orchestrator"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
INAPP = NotificationChannel.INAPP
CHAT = NotificationChannel.TELEGRAM
OPERATION = {"claim": "claim", "send_chat": "send", "record": "record", "announce": "announce"}
#: The gate the real code is parked on in each phase of the model.
PHASE_GATE = {"claim": "claim", "send": "send", "record": "record", "announce": "announce"}


def _request() -> NotificationRequest:
    return NotificationRequest(
        id="notif-1",
        user_id=USER_ID,
        source=NotificationSourceEnum.AI_TODO_ADDED,
        type=NotificationType.INFO,
        priority=2,
        channels=[
            ChannelConfig(channel_type=INAPP, enabled=True, priority=1),
            ChannelConfig(channel_type=CHAT, enabled=True, priority=2),
        ],
        content=NotificationContent(title="Reminder", body="Stand up"),
        details=TaskNotification(kind=NotificationKind.TASK, task_id="task-1"),
    )


class _World:
    """The stored notification, its channel rows, and what the chat and the websocket were sent."""

    def __init__(self, scheduler: Scheduler, request: NotificationRequest) -> None:
        self.scheduler = scheduler
        self.request = request
        self.stored = False
        self.channels: dict[str, ChannelDeliveryStatus] = {}
        self.chat_sends = 0
        self.announced = 0
        self.scenario: dict[str, str] = {}
        self.record_gated: set[str] = set()

    async def insert_if_absent(self, *_: object) -> bool:
        await self.scheduler.gate("claim")
        first = not self.stored
        self.stored = True
        return first

    async def claim_channel(self, _: str, channel: str) -> bool:
        if channel in self.channels:
            return False
        self.channels[channel] = ChannelDeliveryStatus(
            channel_type=channel, status=NotificationStatus.PENDING
        )
        return True

    async def _record_gate(self) -> None:
        actor = current_actor()
        if actor not in self.record_gated:
            self.record_gated.add(actor)
            await self.scheduler.gate("record")

    async def record_channel(self, _: str, outcome: ChannelDeliveryStatus) -> None:
        await self._record_gate()
        self.channels[outcome.channel_type] = outcome

    async def get_notification(self, *_: object) -> NotificationRecord:
        await self._record_gate()
        return NotificationRecord(
            id=self.request.id,
            user_id=USER_ID,
            status=NotificationStatus.PENDING,
            created_at=self.request.created_at,
            original_request=self.request,
            channels=list(self.channels.values()),
        )

    async def deliver(self, *_: object) -> ChannelDeliveryStatus:
        await self.scheduler.gate("send")
        self.chat_sends += 1
        if self.scenario[current_actor()] == "fails":
            raise RuntimeError("telegram is down")
        return ChannelDeliveryStatus(
            channel_type=CHAT, status=NotificationStatus.DELIVERED, delivered_at=datetime.now(UTC)
        )

    async def broadcast(self, *_: object) -> None:
        await self.scheduler.gate("announce")
        self.announced += 1


async def replay(behaviour: Behaviour) -> None:
    """Drive the real code through behaviour, checking it against the model after every step."""
    scheduler = Scheduler()
    request = _request()
    world = _World(scheduler, request)
    storage = MagicMock()
    storage.get_notification = world.get_notification
    storage.update_notification = AsyncMock()
    orchestrator = NotificationOrchestrator(email_renderers={}, storage=storage)
    adapter = MagicMock()
    adapter.channel_type = CHAT
    adapter.can_handle.return_value = True
    adapter.transform = AsyncMock(return_value={})
    adapter.deliver = world.deliver
    orchestrator.channel_adapters = {CHAT: adapter}

    async def take(step: Step) -> None:
        attempt = str(step.arguments[0])
        if step.action == "start":
            world.scenario[attempt] = str(step.arguments[1])
            await scheduler.spawn(attempt, orchestrator.notify(request))
        elif step.action == "crash":
            await scheduler.crash(attempt)
        else:
            await scheduler.step(attempt, OPERATION[step.action])

    async def check(state: dict[str, object]) -> None:
        _check(state, world, scheduler)

    with ExitStack() as stack:
        for name, stub in {
            "insert_if_absent": world.insert_if_absent,
            "claim_channel": world.claim_channel,
            "record_channel": world.record_channel,
        }.items():
            stack.enter_context(patch(f"{MODULE}.notification_repository.{name}", stub))
        stack.enter_context(patch(f"{MODULE}.websocket_manager.broadcast_to_user", world.broadcast))
        # The account lock is a read of its own, before the protocol starts: this owner is staying.
        stack.enter_context(patch(f"{MODULE}.is_being_deleted", AsyncMock(return_value=False)))
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()


def _check(state: dict[str, object], world: _World, scheduler: Scheduler) -> None:
    _expect("inapp claimed", state["claimed_inapp"], INAPP in world.channels)
    _expect("chat claimed", state["claimed_chat"], CHAT in world.channels)
    _expect("chat sends", state["chat_sends"], world.chat_sends)
    stored = INAPP in world.channels and world.channels[INAPP].reached_user
    _expect("in-app delivery stored", state["inapp_stored"], stored)
    _expect("announcements", state["announced"], world.announced)
    phases = state["phase"]
    assert isinstance(phases, dict)
    for attempt, phase in phases.items():
        if phase == "idle":
            continue
        if phase == "done":
            _expect(f"{attempt} finished", "finished", scheduler.at(attempt))
            if isinstance(scheduler.outcome(attempt), BaseException):
                raise ConformanceError(f"{attempt} raised {scheduler.outcome(attempt)!r}")
        elif phase == "crashed":
            _expect(f"{attempt} ended", "finished", scheduler.at(attempt))
        else:
            if scheduler.at(attempt) == "finished":
                raise ConformanceError(f"{attempt} ended early with {scheduler.outcome(attempt)!r}")
            _expect(f"{attempt}'s next step", PHASE_GATE[str(phase)], scheduler.at(attempt))


def _expect(what: str, model: object, real: object) -> None:
    if model != real:
        raise ConformanceError(f"{what}: model has {model!r}, the real code has {real!r}")
