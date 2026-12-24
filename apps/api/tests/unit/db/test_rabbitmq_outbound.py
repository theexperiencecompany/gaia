"""Unit tests for the RabbitMQ outbound publish + topology logic.

Mocks only the aio-pika channel (the I/O boundary) and exercises the real
reconnect-retry, declare-or-not, and dead-letter topology code.
"""

import asyncio
from collections.abc import Awaitable
import time
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import aio_pika
from aio_pika.exceptions import ChannelPreconditionFailed, PublishError
from pamqp.commands import Basic
import pytest

from app.constants.log_tags import LogTag
from app.constants.outbound import OUTBOUND_DLX, OUTBOUND_QUEUES, dlq_name, work_queue_arguments
from app.db import rabbitmq
from app.db.rabbitmq import RabbitMQPublisher
from tests.helpers import captured_wide_event, last_await


@pytest.fixture
def connected_publisher() -> tuple[RabbitMQPublisher, MagicMock]:
    """Return a publisher whose connection/channel report healthy, so ensure_connected is a no-op."""
    pub = RabbitMQPublisher("amqp://test")
    pub.connection = MagicMock(is_closed=False)
    channel = MagicMock(is_closed=False)
    channel.default_exchange.publish = AsyncMock()
    channel.declare_queue = AsyncMock()
    channel.declare_exchange = AsyncMock()
    pub.channel = channel
    # Simulate the topology already declared, isolating the publish path.
    pub._outbound_topology_declared = True
    return pub, channel


def _returned() -> PublishError:
    """Build what the client raises when the broker hands a message back because no queue took it."""
    frame = Basic.Return(reply_code=312, reply_text="NO_ROUTE", routing_key="outbound.whatsapp")
    return PublishError(MagicMock(delivery=frame), frame)


@pytest.mark.asyncio
class TestPublishWithRetry:
    async def test_publish_outbound_does_not_declare_the_queue(self, connected_publisher) -> None:
        pub, channel = connected_publisher
        await pub.publish_outbound("outbound.whatsapp", b"{}")
        channel.default_exchange.publish.assert_awaited_once()
        channel.declare_queue.assert_not_awaited()  # topology is pre-declared

    async def test_publish_outbound_routes_to_the_queue_it_was_given(
        self, connected_publisher
    ) -> None:
        """The routing key is the queue name on the default exchange, which has no binding to fall back on."""
        pub, channel = connected_publisher
        await pub.publish_outbound("outbound.whatsapp", b"{}")
        assert (
            last_await(channel.default_exchange.publish).kwargs["routing_key"]
            == "outbound.whatsapp"
        )

    async def test_publish_outbound_stamps_the_broker_ttl(self, connected_publisher) -> None:
        """The TTL rides on the AMQP message so the broker expires it with no consumer."""
        pub, channel = connected_publisher
        await pub.publish_outbound("outbound.whatsapp", b"{}", expiration=3600)
        message = last_await(channel.default_exchange.publish).args[0]
        assert message.expiration == 3600

    async def test_every_published_message_is_persistent(self, connected_publisher) -> None:
        """A durable queue only keeps persistent messages; published transient, a reply is lost on restart while the queue survives."""
        pub, channel = connected_publisher
        await pub.publish_outbound("outbound.whatsapp", b"{}")
        message = last_await(channel.default_exchange.publish).args[0]
        assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT

    async def test_publish_outbound_retries_once_then_succeeds(self, connected_publisher) -> None:
        pub, channel = connected_publisher
        channel.default_exchange.publish.side_effect = [RuntimeError("boom"), None]

        async with captured_wide_event() as wide:
            await pub.publish_outbound("outbound.whatsapp", b"{}")

        # First attempt failed, reconnect path retried and succeeded.
        assert channel.default_exchange.publish.await_count == 2
        # Asserted whole: blanking any field left a warning that names nothing.
        assert wide["warnings"] == [
            {
                "msg": f"{LogTag.STARTUP} Failed to publish to RabbitMQ, attempting recovery",
                "queue_name": "outbound.whatsapp",
                "error": "boom",
                "error_type": "RuntimeError",
            }
        ]

    async def test_publish_outbound_raises_when_both_attempts_fail(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        channel.default_exchange.publish.side_effect = RuntimeError("down")

        async with captured_wide_event() as wide:
            with pytest.raises(RuntimeError):
                await pub.publish_outbound("outbound.whatsapp", b"{}")

        assert channel.default_exchange.publish.await_count == 2
        # The propagating exception carries no queue, so this entry is the
        # only record of which conversation went silent.
        assert wide["errors"] == [
            {
                "msg": (
                    f"{LogTag.STARTUP} Publish to RabbitMQ failed after retry — message dropped"
                ),
                "queue_name": "outbound.whatsapp",
                "error": "down",
                "error_type": "RuntimeError",
            }
        ]

    async def test_a_message_no_queue_took_is_sent_again_once_the_queue_exists(
        self, connected_publisher
    ) -> None:
        """The broker lost the queue: the reply was dropped and reported as sent."""
        pub, channel = connected_publisher
        steps: list[str] = []
        channel.default_exchange.publish.side_effect = [_returned(), None]
        pub.declare_outbound_topology = AsyncMock(side_effect=lambda: steps.append("declared"))

        await pub.publish_outbound("outbound.whatsapp", b"{}")

        assert steps == ["declared"]
        first, second = channel.default_exchange.publish.await_args_list
        assert second == first
        assert second.args[0].body == b"{}"
        assert second.kwargs == {"routing_key": "outbound.whatsapp"}

    async def test_a_message_no_queue_ever_takes_is_a_failure(self, connected_publisher) -> None:
        pub, channel = connected_publisher
        channel.default_exchange.publish.side_effect = [_returned(), _returned()]
        pub.declare_outbound_topology = AsyncMock()

        with pytest.raises(PublishError):
            await pub.publish_outbound("outbound.whatsapp", b"{}")

    async def test_no_channel_after_connecting_is_a_named_failure(
        self, connected_publisher
    ) -> None:
        pub, _ = connected_publisher
        pub.channel = None
        pub.ensure_connected = AsyncMock()

        with pytest.raises(RuntimeError, match="^Failed to establish RabbitMQ connection$"):
            await pub.publish_outbound("outbound.whatsapp", b"{}")

    async def test_a_failure_that_is_not_a_missing_queue_declares_nothing_again(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        channel.default_exchange.publish.side_effect = [RuntimeError("boom"), None]
        pub.declare_outbound_topology = AsyncMock()

        await pub.publish_outbound("outbound.whatsapp", b"{}")

        pub.declare_outbound_topology.assert_not_awaited()

    async def test_the_channel_raises_for_a_message_that_comes_back(self, monkeypatch) -> None:
        connection = MagicMock(channel=AsyncMock())
        monkeypatch.setattr(aio_pika, "connect_robust", AsyncMock(return_value=connection))

        await RabbitMQPublisher("amqp://test").connect()

        connection.channel.assert_awaited_once_with(on_return_raises=True)


@pytest.mark.asyncio
class TestDeclareOutboundTopology:
    async def test_declares_dlx_work_queues_and_bound_dlqs(self, connected_publisher) -> None:
        pub, channel = connected_publisher
        dlx = MagicMock()
        channel.declare_exchange = AsyncMock(return_value=dlx)
        queue_mock = MagicMock()
        queue_mock.bind = AsyncMock()
        channel.declare_queue = AsyncMock(return_value=queue_mock)

        await pub.declare_outbound_topology()

        channel.declare_exchange.assert_awaited_once_with(
            OUTBOUND_DLX, aio_pika.ExchangeType.DIRECT, durable=True
        )

        declared = [c.args[0] for c in channel.declare_queue.call_args_list]
        for queue in OUTBOUND_QUEUES.values():
            assert queue in declared  # work queue
            assert dlq_name(queue) in declared  # its dead-letter queue

        # Each work queue carries the exact dead-letter arguments the bot
        # consumer also declares — a divergence here is PRECONDITION_FAILED.
        wa = next(
            c for c in channel.declare_queue.call_args_list if c.args[0] == "outbound.whatsapp"
        )
        assert wa.kwargs["arguments"] == {
            "x-dead-letter-exchange": "outbound.dlx",
            "x-dead-letter-routing-key": "outbound.whatsapp.dlq",
        }

        # Every DLQ is bound to the DLX.
        assert queue_mock.bind.await_count == len(OUTBOUND_QUEUES)


@pytest.mark.asyncio
class TestLazyOutboundTopologyDeclare:
    """The first publish_outbound declares the topology lazily so a message never outruns the declaration."""

    async def test_first_publish_declares_topology_then_publishes(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        pub._outbound_topology_declared = False  # nothing declared yet
        channel.declare_exchange = AsyncMock(return_value=MagicMock())
        queue_mock = MagicMock(bind=AsyncMock())
        channel.declare_queue = AsyncMock(return_value=queue_mock)

        await pub.publish_outbound("outbound.whatsapp", b"{}")

        channel.declare_exchange.assert_awaited_once()  # topology declared lazily
        channel.default_exchange.publish.assert_awaited_once()  # then the message
        assert pub._outbound_topology_declared is True

    async def test_a_queue_with_other_arguments_is_reported_and_the_rest_still_declared(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        pub._outbound_topology_declared = False
        divergent = next(iter(OUTBOUND_QUEUES.values()))
        opened: list[str] = []
        channel.reopen = AsyncMock(side_effect=lambda: opened.append("reopened"))

        async def declare_queue(name: str, **_kwargs: object) -> MagicMock:
            opened.append(name)
            if name == divergent:
                raise ChannelPreconditionFailed("inequivalent arg")
            return MagicMock(bind=AsyncMock())

        channel.declare_queue = AsyncMock(side_effect=declare_queue)

        async with captured_wide_event() as wide:
            await pub.publish_outbound("outbound.whatsapp", b"{}")
            await pub.publish_outbound("outbound.whatsapp", b"{}")

        expected: list[str] = []
        for queue in OUTBOUND_QUEUES.values():
            expected += [dlq_name(queue), queue, *(["reopened"] if queue == divergent else [])]
        assert opened == expected  # each once, and the channel reopened before the next
        assert channel.default_exchange.publish.await_count == 2
        assert wide["errors"] == [
            {
                "msg": (
                    f"{LogTag.STARTUP} Outbound topology has divergent arguments; "
                    "using it as it is. Delete or migrate it to reconcile."
                ),
                "name": divergent,
                "error": "inequivalent arg",
            }
        ]

    async def test_a_dead_letter_queue_with_other_arguments_is_reported_by_name(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        channel.reopen = AsyncMock()
        divergent = dlq_name("outbound.whatsapp")

        async def declare_queue(name: str, **_kwargs: object) -> MagicMock:
            if name == divergent:
                raise ChannelPreconditionFailed("inequivalent arg")
            return MagicMock(bind=AsyncMock())

        channel.declare_queue = AsyncMock(side_effect=declare_queue)

        async with captured_wide_event() as wide:
            await pub.declare_outbound_topology()

        assert [error["name"] for error in wide["errors"]] == [divergent]

    async def test_an_exchange_with_other_arguments_is_reported_by_name(
        self, connected_publisher
    ) -> None:
        pub, channel = connected_publisher
        channel.reopen = AsyncMock()
        channel.declare_exchange = AsyncMock(side_effect=ChannelPreconditionFailed("inequivalent"))
        channel.declare_queue = AsyncMock(return_value=MagicMock(bind=AsyncMock()))

        async with captured_wide_event() as wide:
            await pub.declare_outbound_topology()

        assert [error["name"] for error in wide["errors"]] == [OUTBOUND_DLX]
        assert channel.declare_queue.await_count == 2 * len(OUTBOUND_QUEUES)

    async def test_non_precondition_declare_error_propagates_and_leaves_flag_false(
        self, connected_publisher
    ) -> None:
        # Only PRECONDITION_FAILED is self-healed; a transient declare failure
        # must propagate, and the flag stays False so the next publish retries.
        pub, channel = connected_publisher
        pub._outbound_topology_declared = False
        channel.declare_exchange = AsyncMock(side_effect=RuntimeError("broker blip"))

        with pytest.raises(RuntimeError, match="broker blip"):
            await pub.publish_outbound("outbound.whatsapp", b"{}")

        assert pub._outbound_topology_declared is False  # will retry next time
        channel.default_exchange.publish.assert_not_awaited()  # never published


class TestAmqpAwaitsAreBounded:
    """Every AMQP await has a deadline, so a stalled broker cannot hang a request.

    Chat-stream is exempt from the request-timeout middleware, so an un-bounded
    publish there hangs the request (and a graceful uvicorn reload) forever.
    """

    async def test_hanging_publish_times_out_instead_of_hanging(
        self, connected_publisher, monkeypatch
    ) -> None:
        pub, channel = connected_publisher
        monkeypatch.setattr(rabbitmq, "RABBITMQ_PUBLISH_TIMEOUT_SECONDS", 0.05)

        async def _never_returns(*args: object, **kwargs: object) -> None:
            await asyncio.sleep(3600)

        channel.default_exchange.publish = AsyncMock(side_effect=_never_returns)

        started = time.monotonic()
        with pytest.raises(TimeoutError):
            await pub.publish_outbound("outbound.whatsapp", b"{}")
        # Both attempts bounded: well under the 3600s hang, not the wall clock.
        assert time.monotonic() - started < 1.0
        assert channel.default_exchange.publish.await_count == 2

    async def test_hanging_publish_ends_in_the_failed_outcome(
        self, connected_publisher, monkeypatch
    ) -> None:
        """The caller contract in outbound_delivery still holds: FAILED, not a hang."""
        pub, channel = connected_publisher
        monkeypatch.setattr(rabbitmq, "RABBITMQ_PUBLISH_TIMEOUT_SECONDS", 0.05)

        async def _never_returns(*args: object, **kwargs: object) -> None:
            await asyncio.sleep(3600)

        channel.default_exchange.publish = AsyncMock(side_effect=_never_returns)

        # Mirrors outbound_delivery's ``except Exception -> OutboundResult.FAILED``.
        try:
            await pub.publish_outbound("outbound.whatsapp", b"{}")
            outcome = "published"
        except Exception:
            outcome = "failed"
        assert outcome == "failed"

    async def test_connect_passes_explicit_timeout_and_heartbeat(self, monkeypatch) -> None:
        pub = RabbitMQPublisher("amqp://test")
        connection = MagicMock(is_closed=False)
        connection.channel = AsyncMock(return_value=MagicMock(is_closed=False))
        connect_robust = AsyncMock(return_value=connection)
        monkeypatch.setattr(aio_pika, "connect_robust", connect_robust)

        await pub.connect()

        kwargs = last_await(connect_robust).kwargs
        assert kwargs["timeout"] == rabbitmq.RABBITMQ_CONNECT_TIMEOUT_SECONDS
        assert kwargs["heartbeat"] == rabbitmq.RABBITMQ_HEARTBEAT_SECONDS

    async def test_concurrent_ensure_connected_creates_one_connection(self, monkeypatch) -> None:
        pub = RabbitMQPublisher("amqp://test")

        async def _slow_connect(*args: object, **kwargs: object) -> MagicMock:
            await asyncio.sleep(0.05)
            connection = MagicMock(is_closed=False)
            connection.channel = AsyncMock(return_value=MagicMock(is_closed=False))
            return connection

        connect_robust = AsyncMock(side_effect=_slow_connect)
        monkeypatch.setattr(aio_pika, "connect_robust", connect_robust)

        await asyncio.gather(*(pub.ensure_connected() for _ in range(5)))

        assert connect_robust.await_count == 1

    async def test_topology_declare_is_bounded(self, connected_publisher, monkeypatch) -> None:
        pub, channel = connected_publisher
        pub._outbound_topology_declared = False
        monkeypatch.setattr(rabbitmq, "RABBITMQ_TOPOLOGY_TIMEOUT_SECONDS", 0.05)

        async def _never_returns(*args: object, **kwargs: object) -> None:
            await asyncio.sleep(3600)

        channel.declare_exchange = AsyncMock(side_effect=_never_returns)

        started = time.monotonic()
        with pytest.raises(TimeoutError):
            await pub.declare_outbound_topology()
        assert time.monotonic() - started < 1.0
        # A timed-out declare must not be recorded as done.
        assert pub._outbound_topology_declared is False


@pytest.mark.asyncio
class TestTopologyArgumentsMatchTheConsumer:
    """Every declaration argument is a contract with the bot consumer: a drifted flag or key is PRECONDITION_FAILED at startup."""

    async def test_each_queue_and_binding_is_declared_exactly(self, connected_publisher) -> None:
        pub, channel = connected_publisher
        dlx = MagicMock()
        channel.declare_exchange = AsyncMock(return_value=dlx)
        queue_mock = MagicMock(bind=AsyncMock())
        channel.declare_queue = AsyncMock(return_value=queue_mock)

        await pub.declare_outbound_topology()

        for queue in OUTBOUND_QUEUES.values():
            channel.declare_queue.assert_any_await(dlq_name(queue), durable=True)
            channel.declare_queue.assert_any_await(
                queue, durable=True, arguments=work_queue_arguments(queue)
            )
            queue_mock.bind.assert_any_await(OUTBOUND_DLX, routing_key=dlq_name(queue))
        assert channel.declare_queue.await_count == 2 * len(OUTBOUND_QUEUES)
        assert pub._outbound_topology_declared is True

    async def test_no_channel_after_connecting_is_a_named_failure(self) -> None:
        pub = RabbitMQPublisher("amqp://test")
        pub.ensure_connected = AsyncMock()

        with pytest.raises(RuntimeError, match="^Failed to establish RabbitMQ connection$"):
            await pub.declare_outbound_topology()

        assert pub._outbound_topology_declared is False

    async def test_a_half_open_connection_is_closed_before_reconnecting(self, monkeypatch) -> None:
        """A connect() timeout between connection and channel leaves an open socket; the reconnect must close it, not just forget it."""
        pub = RabbitMQPublisher("amqp://test")
        stale = MagicMock(is_closed=False)
        stale.close = AsyncMock()
        pub.connection = stale
        pub.channel = None
        fresh = MagicMock(is_closed=False)
        fresh.channel = AsyncMock(return_value=MagicMock(is_closed=False))
        monkeypatch.setattr(aio_pika, "connect_robust", AsyncMock(return_value=fresh))

        await pub.ensure_connected()

        stale.close.assert_awaited_once()
        assert pub.connection is fresh

    async def test_a_stale_connection_that_will_not_close_does_not_block_the_reconnect(
        self, monkeypatch
    ) -> None:
        pub = RabbitMQPublisher("amqp://test")
        stale = MagicMock(is_closed=False)
        stale.close = AsyncMock(side_effect=RuntimeError("socket gone"))
        pub.connection = stale
        pub.channel = None
        fresh = MagicMock(is_closed=False)
        fresh.channel = AsyncMock(return_value=MagicMock(is_closed=False))
        monkeypatch.setattr(aio_pika, "connect_robust", AsyncMock(return_value=fresh))

        await pub.ensure_connected()

        assert pub.connection is fresh

    async def test_connect_dials_the_configured_url(self, monkeypatch) -> None:
        pub = RabbitMQPublisher("amqp://broker.example/vhost")
        connection = MagicMock(is_closed=False)
        connection.channel = AsyncMock(return_value=MagicMock(is_closed=False))
        connect_robust = AsyncMock(return_value=connection)
        monkeypatch.setattr(aio_pika, "connect_robust", connect_robust)

        await pub.connect()

        assert last_await(connect_robust).args == ("amqp://broker.example/vhost",)


async def _load_publisher() -> RabbitMQPublisher:
    return await cast(
        "Awaitable[RabbitMQPublisher]", rabbitmq.init_rabbitmq_publisher().loader_func()
    )


async def test_the_publisher_connects_to_the_configured_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rabbitmq.settings, "RABBITMQ_URL", "amqp://configured")
    with patch.object(RabbitMQPublisher, "connect", new=AsyncMock()) as connect:
        publisher = await _load_publisher()

    connect.assert_awaited_once()
    assert publisher.amqp_url == "amqp://configured"


async def test_an_unset_url_is_named_instead_of_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rabbitmq.settings, "RABBITMQ_URL", None)

    with pytest.raises(RuntimeError, match="^RABBITMQ_URL is not set$"):
        await _load_publisher()


async def test_the_publisher_comes_from_its_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = RabbitMQPublisher("amqp://test")
    aget = AsyncMock(return_value=publisher)
    monkeypatch.setattr(rabbitmq.providers, "aget", aget)

    assert await rabbitmq.get_rabbitmq_publisher() is publisher
    aget.assert_awaited_once_with("rabbitmq_publisher")

    aget.return_value = None
    with pytest.raises(RuntimeError, match="^RabbitMQ publisher not available$"):
        await rabbitmq.get_rabbitmq_publisher()
