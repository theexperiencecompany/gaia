import asyncio
from collections.abc import Awaitable, Callable
import contextlib
from functools import partial
from typing import cast

import aio_pika
from aio_pika import Message
from aio_pika.abc import AbstractChannel, AbstractRobustConnection
from aio_pika.exceptions import ChannelPreconditionFailed, PublishError

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.outbound import (
    OUTBOUND_DLX,
    OUTBOUND_QUEUES,
    RABBITMQ_CONNECT_TIMEOUT_SECONDS,
    RABBITMQ_HEARTBEAT_SECONDS,
    RABBITMQ_PUBLISH_TIMEOUT_SECONDS,
    RABBITMQ_TOPOLOGY_TIMEOUT_SECONDS,
    dlq_name,
    work_queue_arguments,
)
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.utils.configured import configured
from shared.py.wide_events import log


async def _declare_dlq(queue_name: str, channel: AbstractChannel) -> None:
    dlq = await channel.declare_queue(dlq_name(queue_name), durable=True)
    await dlq.bind(OUTBOUND_DLX, routing_key=dlq_name(queue_name))


async def _declare_work_queue(queue_name: str, channel: AbstractChannel) -> None:
    await channel.declare_queue(
        queue_name, durable=True, arguments=work_queue_arguments(queue_name)
    )


class RabbitMQPublisher:
    def __init__(self, amqp_url: str) -> None:
        self.amqp_url = amqp_url
        self.connection: AbstractRobustConnection | None = None
        self.channel: AbstractChannel | None = None
        self._outbound_topology_declared: bool = False
        # Serializes reconnects so concurrent publishers cannot each open a
        # connection (and leak all but the last one).
        self._connect_lock = asyncio.Lock()

    async def connect(self) -> None:
        """Connect to RabbitMQ and create channel."""
        if self.connection is None:
            log.debug(f"{LogTag.STARTUP} Establishing RabbitMQ connection")
            self.connection = await aio_pika.connect_robust(
                self.amqp_url,
                timeout=RABBITMQ_CONNECT_TIMEOUT_SECONDS,
                heartbeat=RABBITMQ_HEARTBEAT_SECONDS,
            )
            # Without this a message no queue takes comes back and still counts as published.
            self.channel = await self.connection.channel(on_return_raises=True)
            log.set(db={"connection_status": "connected", "backend": "rabbitmq"})
            log.info(f"{LogTag.STARTUP} RabbitMQ connection established")

    async def is_connected(self) -> bool:
        """Check if the RabbitMQ connection is still active."""
        try:
            return (
                self.connection is not None
                and not self.connection.is_closed
                and self.channel is not None
                and not self.channel.is_closed
            )
        except Exception:
            return False

    async def ensure_connected(self) -> None:
        """Ensure connection is active, reconnect if necessary.

        This is critical for ARQ workers where connections can timeout
        during long-running tasks. FastAPI main app stays connected via
        the WebSocket consumer, but ARQ workers only publish sporadically.
        """
        if await self.is_connected():
            return
        async with self._connect_lock:
            # Double-checked: another waiter may have reconnected while we
            # queued on the lock.
            if await self.is_connected():
                return
            log.info(f"{LogTag.STARTUP} RabbitMQ connection not active, reconnecting...")
            # A connection can be open with no channel (connect() timed out
            # between the two); forgetting it would leak the socket and its
            # heartbeat task, once per timeout.
            if self.connection is not None and not self.connection.is_closed:
                with contextlib.suppress(Exception):
                    await self.connection.close()
            # Reset connection state
            self.connection = None
            self.channel = None
            self._outbound_topology_declared = False
            # Reconnect
            await self.connect()
            log.info(f"{LogTag.STARTUP} RabbitMQ reconnected successfully")

    async def declare_outbound_topology(self) -> None:
        """Idempotently declare the outbound DLX, work queues, and DLQs.

        Declaration arguments MUST match the bot consumer's (see
        libs/shared/ts/src/bots/consumer/topology.ts) or RabbitMQ rejects
        the redeclare with PRECONDITION_FAILED. Safe to call on every startup;
        the durable queues persist so messages survive while a bot is offline.
        """

        async def _declare() -> None:
            await self.ensure_connected()
            await self._declare_one(
                OUTBOUND_DLX,
                lambda channel: channel.declare_exchange(
                    OUTBOUND_DLX, aio_pika.ExchangeType.DIRECT, durable=True
                ),
            )
            for queue_name in OUTBOUND_QUEUES.values():
                await self._declare_one(dlq_name(queue_name), partial(_declare_dlq, queue_name))
                await self._declare_one(queue_name, partial(_declare_work_queue, queue_name))

        await asyncio.wait_for(_declare(), timeout=RABBITMQ_TOPOLOGY_TIMEOUT_SECONDS)
        self._outbound_topology_declared = True

    async def _declare_one(
        self, name: str, declare: Callable[[AbstractChannel], Awaitable[object]]
    ) -> None:
        """Run declare; one that exists with other arguments is reported and still used as it is.

        RabbitMQ closes the channel on that refusal, so it is opened again for the ones after it.
        """
        if not self.channel:
            raise RuntimeError("Failed to establish RabbitMQ connection")
        try:
            await declare(self.channel)
        except ChannelPreconditionFailed as e:
            log.error(
                f"{LogTag.STARTUP} Outbound topology has divergent arguments; using it as it is. "
                "Delete or migrate it to reconcile.",
                name=name,
                error=str(e),
            )
            await self.channel.reopen()

    async def _publish(self, queue_name: str, message: Message) -> None:
        """Publish once and wait for the broker to take it; PublishError when no queue did."""
        await self.ensure_connected()
        if not self.channel:
            raise RuntimeError("Failed to establish RabbitMQ connection")
        await self.channel.default_exchange.publish(message, routing_key=queue_name)

    async def publish_outbound(
        self, queue_name: str, body: bytes, *, expiration: int | None = None
    ) -> None:
        """Publish to an outbound work queue, reconnecting and retrying once.

        expiration is the broker-side TTL in seconds; past it the message dead-letters. Topology
        is declared lazily before the first publish, and again when the broker has no such queue.
        """
        if not self._outbound_topology_declared:
            await self.declare_outbound_topology()
        message = Message(
            body, delivery_mode=aio_pika.DeliveryMode.PERSISTENT, expiration=expiration
        )
        try:
            await asyncio.wait_for(
                self._publish(queue_name, message), timeout=RABBITMQ_PUBLISH_TIMEOUT_SECONDS
            )
        except Exception as e:
            log.warning(
                f"{LogTag.STARTUP} Failed to publish to RabbitMQ, attempting recovery",
                queue_name=queue_name,
                error=str(e),
                error_type=type(e).__name__,
            )
            if isinstance(e, PublishError):
                # pragma: no mutate start — read only as a truth test
                self._outbound_topology_declared = False
                # pragma: no mutate end
            try:
                if not self._outbound_topology_declared:
                    await self.declare_outbound_topology()
                await asyncio.wait_for(
                    self._publish(queue_name, message), timeout=RABBITMQ_PUBLISH_TIMEOUT_SECONDS
                )
            except Exception as retry_error:
                # Where a bot reply is actually lost. One attempt failing is
                # routine and recovers; both failing is the incident, and the
                # propagating exception does not say which queue it was.
                log.error(
                    f"{LogTag.STARTUP} Publish to RabbitMQ failed after retry — message dropped",
                    queue_name=queue_name,
                    error=str(retry_error),
                    error_type=type(retry_error).__name__,
                )
                raise
            log.info(
                f"{LogTag.STARTUP} Successfully published after reconnection",
                queue_name=queue_name,
            )

    async def close(self) -> None:
        """Close RabbitMQ connection and channel."""
        if self.channel:
            await self.channel.close()
            log.debug(f"{LogTag.STARTUP} RabbitMQ channel closed")
        if self.connection:
            await self.connection.close()
            log.info(f"{LogTag.STARTUP} RabbitMQ connection closed")


@lazy_provider(
    name="rabbitmq_publisher",
    required_keys=[settings.RABBITMQ_URL],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=True,
    warning_message="RabbitMQ URL not configured. Message publishing features will be disabled.",
)
async def init_rabbitmq_publisher() -> RabbitMQPublisher:
    """
    Initialize RabbitMQ publisher with connection.

    Returns:
        RabbitMQPublisher: Connected RabbitMQ publisher instance
    """
    log.debug(f"{LogTag.STARTUP} Initializing RabbitMQ publisher")

    rabbitmq_url = configured(settings.RABBITMQ_URL, "RABBITMQ_URL")
    publisher = RabbitMQPublisher(rabbitmq_url)
    await publisher.connect()

    return publisher


async def get_rabbitmq_publisher() -> RabbitMQPublisher:
    """Get the RabbitMQ publisher from the lazy provider.

    Raises:
        RuntimeError: If the publisher is not available.
    """
    publisher_instance = cast(
        "RabbitMQPublisher | None", await providers.aget("rabbitmq_publisher")
    )
    if publisher_instance is None:
        raise RuntimeError("RabbitMQ publisher not available")
    return publisher_instance


async def declare_outbound_topology_on_startup() -> None:
    """Declare the outbound bot-message queue topology at startup.

    No-op when RabbitMQ is unconfigured (e.g. local dev without a broker).
    """
    try:
        publisher = await get_rabbitmq_publisher()
        await publisher.declare_outbound_topology()
    except Exception as e:
        # Best-effort: a missing/unreachable broker must not crash-loop startup —
        # the first publish reconnects and re-declares the topology.
        log.warning(f"{LogTag.STARTUP} Outbound topology not declared at startup", error=str(e))
        return
    log.info(f"{LogTag.STARTUP} Outbound message topology declared")
