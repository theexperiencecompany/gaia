"""Integration tests for RabbitMQPublisher.

Patches aio_pika.connect_robust at the AMQP boundary so no real broker
connection is ever made.  All other code paths — idempotency guards, delivery
mode, auto-connect — run through the real RabbitMQPublisher implementation.

Design invariants (tests are written to enforce these):
- Removing the if self.connection is None guard  → test_connect_is_idempotent FAILS
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.db.rabbitmq import RabbitMQPublisher

# ---------------------------------------------------------------------------
# Helpers / shared fixtures
# ---------------------------------------------------------------------------


def _make_mock_channel() -> AsyncMock:
    """Return a mock channel whose declare_queue returns a mock queue."""
    channel = AsyncMock()
    queue = AsyncMock()
    channel.declare_queue = AsyncMock(return_value=queue)
    # default_exchange.publish must be awaitable
    channel.default_exchange = AsyncMock()
    channel.default_exchange.publish = AsyncMock()
    channel.is_closed = False
    return channel


def _make_mock_connection(channel: AsyncMock) -> AsyncMock:
    """Return a mock AbstractRobustConnection backed by *channel*."""
    connection = AsyncMock()
    connection.channel = AsyncMock(return_value=channel)
    connection.close = AsyncMock()
    connection.is_closed = False
    return connection


@pytest.fixture
def mock_channel() -> AsyncMock:
    return _make_mock_channel()


@pytest.fixture
def mock_connection(mock_channel: AsyncMock) -> AsyncMock:
    return _make_mock_connection(mock_channel)


@pytest.fixture
def publisher() -> RabbitMQPublisher:
    """Fresh RabbitMQPublisher — not yet connected."""
    return RabbitMQPublisher(
        amqp_url="amqp://guest:guest@localhost/"  # pragma: allowlist secret
    )


# ---------------------------------------------------------------------------
# Shared context-manager helper
# ---------------------------------------------------------------------------


def _patch_connect_robust(mock_connection: AsyncMock):
    """Return a patcher for aio_pika.connect_robust → mock_connection."""
    return patch(
        "aio_pika.connect_robust",
        new=AsyncMock(return_value=mock_connection),
    )


# ---------------------------------------------------------------------------
# 1. connect()
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestConnect:
    async def test_connect_establishes_connection_and_channel(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """After connect(), both .connection and .channel must be set."""
        with _patch_connect_robust(mock_connection):
            await publisher.connect()

        assert publisher.connection is mock_connection
        assert publisher.channel is mock_channel

    async def test_connect_is_idempotent(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
    ):
        """Must fail if the self.connection is None guard is removed from connect()."""
        with patch(
            "aio_pika.connect_robust",
            new=AsyncMock(return_value=mock_connection),
        ) as mock_robust:
            await publisher.connect()
            await publisher.connect()

        mock_robust.assert_called_once()


# ---------------------------------------------------------------------------
# 2. publish_outbound()
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestPublishOutbound:
    async def test_a_fresh_publisher_connects_and_sends_the_body_it_was_given(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        payload = b'{"event": "user.created", "id": 42}'
        with _patch_connect_robust(mock_connection) as mock_robust:
            await publisher.publish_outbound("outbound.telegram", payload)

        mock_robust.assert_called_once()
        (message,), kwargs = mock_channel.default_exchange.publish.call_args
        assert message.body == payload
        assert kwargs == {"routing_key": "outbound.telegram"}


# ---------------------------------------------------------------------------
# 3. close()
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestClose:
    async def test_close_closes_connection(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """close() must call connection.close() on a connected publisher."""
        with _patch_connect_robust(mock_connection):
            await publisher.connect()
            await publisher.close()

        mock_connection.close.assert_called_once()

    async def test_close_closes_channel(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """close() must also call channel.close() before closing the connection."""
        with _patch_connect_robust(mock_connection):
            await publisher.connect()
            await publisher.close()

        mock_channel.close.assert_called_once()

    async def test_close_when_not_connected_is_safe(
        self,
        publisher: RabbitMQPublisher,
    ):
        """close() must not raise when .connection and .channel are both still None."""
        await publisher.close()  # must not raise


# ---------------------------------------------------------------------------
# 4. is_connected() / ensure_connected()
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestIsConnected:
    async def test_is_connected_returns_false_before_connect(
        self,
        publisher: RabbitMQPublisher,
    ):
        result = await publisher.is_connected()
        assert result is False

    async def test_is_connected_returns_true_after_connect(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        with _patch_connect_robust(mock_connection):
            await publisher.connect()

        result = await publisher.is_connected()
        assert result is True

    async def test_is_connected_returns_false_when_connection_closed(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """A closed connection must be reported as not connected."""
        with _patch_connect_robust(mock_connection):
            await publisher.connect()

        mock_connection.is_closed = True
        result = await publisher.is_connected()
        assert result is False

    async def test_is_connected_returns_false_when_channel_closed(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """A closed channel must be reported as not connected."""
        with _patch_connect_robust(mock_connection):
            await publisher.connect()

        mock_channel.is_closed = True
        result = await publisher.is_connected()
        assert result is False

    async def test_ensure_connected_reconnects_when_connection_lost(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
        mock_channel: AsyncMock,
    ):
        """ensure_connected() must re-run connect() when is_connected() is False."""
        with patch(
            "aio_pika.connect_robust",
            new=AsyncMock(return_value=mock_connection),
        ) as mock_robust:
            await publisher.connect()
            assert mock_robust.call_count == 1

            # Simulate a dropped connection
            mock_connection.is_closed = True

            await publisher.ensure_connected()

        # connect_robust must have been called a second time for reconnection
        assert mock_robust.call_count == 2

    async def test_ensure_connected_does_not_reconnect_when_healthy(
        self,
        publisher: RabbitMQPublisher,
        mock_connection: AsyncMock,
    ):
        """ensure_connected() must be a no-op when the connection is healthy."""
        with patch(
            "aio_pika.connect_robust",
            new=AsyncMock(return_value=mock_connection),
        ) as mock_robust:
            await publisher.connect()
            assert mock_robust.call_count == 1

            await publisher.ensure_connected()

        # Still exactly one call — no redundant reconnection
        mock_robust.assert_called_once()
