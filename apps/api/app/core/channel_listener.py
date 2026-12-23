"""One long-lived subscription to a Redis channel, shared by everything this process listens to.

Redis pub/sub keeps nothing: a message published while the connection is down is lost for good,
and the client may reconnect without the caller noticing. So a listener whose messages change
state it keeps passes catch_up, which re-reads that state from where it is stored. It runs on
every subscribe acknowledgement: a change made before it is read, a change made after is heard.
"""

import asyncio
from collections.abc import Awaitable, Callable
import contextlib

from pydantic import BaseModel

from app.db.redis import redis_cache
from shared.py.wide_events import log, log_context

#: How long a listener waits before it subscribes again after Redis dropped it.
RESUBSCRIBE_SECONDS = 5.0


class _Message(BaseModel):
    """What the client reads off a subscription: a published text, or an acknowledgement's channel count."""

    type: str
    data: str | int


class ChannelListener:
    """Hand every message on channel to on_message, for as long as the process runs.

    name is the wide event each subscription's lifetime emits. on_message owns a bad message;
    an error it or catch_up raises ends the subscription, and the next one catches up.
    """

    def __init__(
        self,
        name: str,
        channel: str,
        on_message: Callable[[str], Awaitable[None]],
        *,
        catch_up: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._name = name
        self._channel = channel
        self._on_message = on_message
        self._catch_up = catch_up
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        """Start listening in the background; a second start is a no-op."""
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self.run())

    async def stop(self) -> None:
        """Stop listening and wait until the subscription is closed."""
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def run(self) -> None:
        """Listen, subscribing again whenever the subscription ends."""
        if redis_cache.redis is None:
            async with log_context(self._name):
                log.error("Channel listener disabled (no Redis)", channel=self._channel)
            return
        while True:
            # Per subscription, not around the loop: that would emit one event at process exit.
            async with log_context(self._name):
                try:
                    await self._listen()
                except Exception as e:
                    log.warning(
                        "Channel listener dropped, resubscribing",
                        channel=self._channel,
                        error=str(e),
                        error_type=type(e).__name__,
                    )
            await asyncio.sleep(RESUBSCRIBE_SECONDS)

    async def _listen(self) -> None:
        """Subscribe once and hand on messages until the connection drops."""
        pubsub = redis_cache.client.pubsub()
        try:
            await pubsub.subscribe(self._channel)
            while True:
                raw = await pubsub.get_message(timeout=None)
                if raw is None:
                    continue
                message = _Message.model_validate(raw)
                if message.type == "subscribe" and self._catch_up is not None:
                    await self._catch_up()
                elif message.type == "message":
                    await self._on_message(str(message.data))
        finally:
            with contextlib.suppress(Exception):
                await pubsub.aclose()
