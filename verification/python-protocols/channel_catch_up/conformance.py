"""Replay the channel model on the real listener and the real runtime-config handlers.

Real: ChannelListener.run and the runtime-config listener's message and catch-up handlers. Stubbed:
the Redis connection (a queue that forgets when it drops, as pub/sub does) and the toolkits read,
which returns the stored version. Each waits at a gate the model steps.
"""

import json
from unittest.mock import AsyncMock, patch

from harness.interleave import ConformanceError, Scheduler, follow
from harness.traces import Behaviour, Step

from app.core import channel_listener, runtime_config_subscriber
from app.db.redis import redis_cache
from app.services.runtime.config_updates import RUNTIME_CONFIG_CHANNEL, USER_TOOLKITS_SCOPE

LISTENER = "listener"
#: Where the real listener is parked for each model phase.
LISTENER_AT = {"down": "subscribe", "subscribed": "read toolkits", "listening": "read message"}
#: The gates each listener action goes through, in order.
OPERATIONS = {
    "subscribe": ("subscribe",),
    "catch_up": ("read toolkits",),
    "hear": ("read message", "read toolkits"),
    "notice": ("read message",),
}


class ForgetfulRedis:
    """One channel, one subscriber: what is published while it is not connected is gone."""

    def __init__(self, scheduler: Scheduler) -> None:
        self._scheduler = scheduler
        self.connected = False
        self.inbox: list[dict[str, object]] = []
        self._acknowledgement: dict[str, object] | None = None

    def pubsub(self) -> "ForgetfulRedis":
        return self

    async def subscribe(self, channel: str) -> None:
        if channel != RUNTIME_CONFIG_CHANNEL:
            raise ConformanceError(f"subscribed to {channel}")
        await self._scheduler.gate("subscribe")
        self.connected = True
        self._acknowledgement = {"type": "subscribe", "data": 1}

    async def get_message(self, **_options: object) -> dict[str, object]:
        if self._acknowledgement is not None:
            acknowledgement, self._acknowledgement = self._acknowledgement, None
            return acknowledgement
        await self._scheduler.gate("read message")
        if not self.connected:
            raise ConnectionError("Connection closed by server.")
        return self.inbox.pop(0)

    async def aclose(self) -> None:
        """Close nothing: the model's drop already did."""

    def publish(self) -> None:
        if self.connected:
            update = json.dumps({"scope": USER_TOOLKITS_SCOPE})
            self.inbox.append({"type": "message", "data": update})

    def drop(self) -> None:
        self.connected = False
        self.inbox.clear()


async def replay(behaviour: Behaviour) -> None:
    """Drive the real listener through behaviour, checking what it holds after every step."""
    scheduler = Scheduler()
    redis = ForgetfulRedis(scheduler)
    stored = held = 0

    async def load_user_toolkits() -> None:
        nonlocal held
        await scheduler.gate("read toolkits")
        held = stored

    async def take(step: Step) -> None:
        nonlocal stored
        if step.action == "save":
            stored += 1
        elif step.action == "publish":
            redis.publish()
        elif step.action == "drop":
            redis.drop()
        else:
            for operation in OPERATIONS[step.action]:
                await scheduler.step(LISTENER, operation)

    async def check(state: dict[str, object]) -> None:
        at = LISTENER_AT[str(state["listener"])]
        if scheduler.at(LISTENER) != at:
            raise ConformanceError(f"model has it at {at}, it is at {scheduler.at(LISTENER)}")
        if (state["stored"], state["held"]) != (stored, held):
            raise ConformanceError(f"model holds {state['held']}, the real code {held}")

    with (
        patch.object(redis_cache, "redis", redis),
        patch.object(channel_listener, "RESUBSCRIBE_SECONDS", 0),
        patch.object(runtime_config_subscriber, "load_user_toolkits", load_user_toolkits),
        patch.object(runtime_config_subscriber, "load_instance_toolkits", AsyncMock()),
        patch.object(runtime_config_subscriber, "invalidate_locally", lambda *_providers: None),
    ):
        await scheduler.spawn(LISTENER, runtime_config_subscriber.runtime_config_listener.run())
        try:
            await follow(behaviour, take, check)
        finally:
            await scheduler.close()
