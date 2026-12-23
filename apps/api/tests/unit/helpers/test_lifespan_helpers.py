"""Tests for app/helpers/lifespan_helpers.py."""

from unittest.mock import AsyncMock, patch

import pytest

from app.config.langfuse import LANGFUSE_PROVIDER_NAME
from app.config.settings import settings
from app.helpers.lifespan_helpers import (
    StartupService,
    _process_results,
    close_checkpointer_manager,
    close_langfuse,
    close_mcp_client_pool,
    close_postgresql_async,
    close_publisher_async,
    close_websocket_async,
    init_websocket_broadcast_listener,
)
from tests.helpers import captured_wide_event

# ---------------------------------------------------------------------------
# Init functions
# ---------------------------------------------------------------------------


@pytest.fixture
def background_work_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BACKGROUND_WORK", True)
    monkeypatch.setattr(settings, "MAINTENANCE_MODE", False)


class TestInitWebsocketBroadcastListener:
    @pytest.mark.asyncio
    async def test_success(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.start_websocket_broadcast_listener",
        ):
            await init_websocket_broadcast_listener()

    @pytest.mark.asyncio
    async def test_error_reraises(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.start_websocket_broadcast_listener",
            side_effect=RuntimeError("ws fail"),
        ):
            async with captured_wide_event() as event:
                with pytest.raises(RuntimeError):
                    await init_websocket_broadcast_listener()
        (error,) = event["errors"]
        assert error["msg"] == "Failed to start WebSocket broadcast listener"
        assert error["error"] == "ws fail"
        assert error["error_type"] == "RuntimeError"


# ---------------------------------------------------------------------------
# Shutdown functions
# ---------------------------------------------------------------------------


class TestClosePostgresqlAsync:
    @pytest.mark.asyncio
    async def test_success(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.close_postgresql_db",
            new_callable=AsyncMock,
        ):
            await close_postgresql_async()

    @pytest.mark.asyncio
    async def test_error_swallowed(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.close_postgresql_db",
            new_callable=AsyncMock,
            side_effect=RuntimeError("pg fail"),
        ):
            # Should not raise
            await close_postgresql_async()


class TestCloseWebsocketAsync:
    @pytest.mark.asyncio
    async def test_success(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.stop_websocket_broadcast_listener",
            new_callable=AsyncMock,
        ):
            await close_websocket_async()

    @pytest.mark.asyncio
    async def test_error_swallowed(self) -> None:
        with patch(
            "app.helpers.lifespan_helpers.stop_websocket_broadcast_listener",
            new_callable=AsyncMock,
            side_effect=RuntimeError("ws stop fail"),
        ):
            async with captured_wide_event() as event:
                await close_websocket_async()
        (error,) = event["errors"]
        assert error["msg"] == "Error stopping WebSocket broadcast listener"
        assert error["error"] == "ws stop fail"
        assert error["error_type"] == "RuntimeError"


class TestClosePublisherAsync:
    @pytest.mark.asyncio
    async def test_not_initialized_skips(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = False
            await close_publisher_async()
            # get_rabbitmq_publisher should not be called
            mock_providers.is_initialized.assert_called_once_with("rabbitmq_publisher")

    @pytest.mark.asyncio
    async def test_initialized_closes(self) -> None:
        mock_publisher = AsyncMock()

        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch(
                "app.helpers.lifespan_helpers.get_rabbitmq_publisher",
                new_callable=AsyncMock,
                return_value=mock_publisher,
            ),
        ):
            mock_providers.is_initialized.return_value = True
            await close_publisher_async()
            mock_publisher.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_publisher_is_none(self) -> None:
        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch(
                "app.helpers.lifespan_helpers.get_rabbitmq_publisher",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            mock_providers.is_initialized.return_value = True
            await close_publisher_async()  # Should not raise

    @pytest.mark.asyncio
    async def test_error_swallowed(self) -> None:
        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch(
                "app.helpers.lifespan_helpers.get_rabbitmq_publisher",
                new_callable=AsyncMock,
                side_effect=RuntimeError("rabbitmq fail"),
            ),
        ):
            mock_providers.is_initialized.return_value = True
            await close_publisher_async()


class TestCloseCheckpointerManager:
    @pytest.mark.asyncio
    async def test_not_initialized_skips(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = False
            await close_checkpointer_manager()

    @pytest.mark.asyncio
    async def test_initialized_closes(self) -> None:
        mock_mgr = AsyncMock()

        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(return_value=mock_mgr)
            await close_checkpointer_manager()
            mock_mgr.close.assert_awaited_once()
            mock_providers.aget.assert_awaited_once_with("checkpointer_manager")

    @pytest.mark.asyncio
    async def test_manager_is_none(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(return_value=None)
            await close_checkpointer_manager()

    @pytest.mark.asyncio
    async def test_error_swallowed(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(side_effect=RuntimeError("ckpt fail"))
            await close_checkpointer_manager()


class TestCloseLangfuse:
    @pytest.mark.asyncio
    async def test_not_initialized_never_builds_a_client(self) -> None:
        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch("app.helpers.lifespan_helpers.get_client") as mock_get_client,
        ):
            mock_providers.is_initialized.return_value = False
            await close_langfuse()
            mock_get_client.assert_not_called()

    @pytest.mark.asyncio
    async def test_initialized_flushes_and_shuts_the_configured_client_down(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "LANGFUSE_PUBLIC_KEY", "pk-lf-test")
        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch("app.helpers.lifespan_helpers.get_client") as mock_get_client,
        ):
            mock_providers.is_initialized.side_effect = lambda name: name == LANGFUSE_PROVIDER_NAME
            await close_langfuse()
            mock_get_client.assert_called_once_with(public_key="pk-lf-test")
            mock_get_client.return_value.shutdown.assert_called_once_with()

    @pytest.mark.asyncio
    async def test_a_failing_shutdown_is_logged_and_does_not_stop_the_teardown(self) -> None:
        with (
            patch("app.helpers.lifespan_helpers.providers") as mock_providers,
            patch("app.helpers.lifespan_helpers.get_client") as mock_get_client,
        ):
            mock_providers.is_initialized.return_value = True
            mock_get_client.return_value.shutdown.side_effect = RuntimeError("export failed")
            async with captured_wide_event() as event:
                await close_langfuse()

        assert event["errors"] == [
            {
                "msg": "Error closing Langfuse",
                "error": "export failed",
                "error_type": "RuntimeError",
            }
        ]


class TestCloseMcpClientPool:
    @pytest.mark.asyncio
    async def test_not_initialized_skips(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = False
            await close_mcp_client_pool()

    @pytest.mark.asyncio
    async def test_initialized_shuts_down(self) -> None:
        mock_pool = AsyncMock()

        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(return_value=mock_pool)
            await close_mcp_client_pool()
            mock_pool.shutdown.assert_awaited_once()
            mock_providers.aget.assert_awaited_once_with("mcp_client_pool")

    @pytest.mark.asyncio
    async def test_pool_is_none(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(return_value=None)
            await close_mcp_client_pool()

    @pytest.mark.asyncio
    async def test_error_swallowed(self) -> None:
        with patch("app.helpers.lifespan_helpers.providers") as mock_providers:
            mock_providers.is_initialized.return_value = True
            mock_providers.aget = AsyncMock(side_effect=RuntimeError("mcp fail"))
            await close_mcp_client_pool()


# ---------------------------------------------------------------------------
# _process_results
# ---------------------------------------------------------------------------


def _svc(name: str, *, required: bool = True) -> StartupService:
    """Build a minimal StartupService for _process_results tests."""
    return StartupService(func=AsyncMock(), name=name, required=required)


class TestProcessResults:
    def test_no_failures(self) -> None:
        # No exceptions means no raise
        _process_results(["ok", 42], [_svc("svc_a"), _svc("svc_b")])

    def test_single_failure_raises(self) -> None:
        results: list[object] = [RuntimeError("boom"), "ok"]
        with pytest.raises(RuntimeError, match="Failed to initialize required services"):
            _process_results(results, [_svc("svc_a"), _svc("svc_b")])

    def test_failure_on_first_iteration(self) -> None:
        """A required service failure always raises RuntimeError."""
        results: list[object] = [RuntimeError("first")]
        with pytest.raises(RuntimeError):
            _process_results(results, [_svc("svc_a")])

    def test_all_success(self) -> None:
        _process_results([None, "result"], [_svc("svc_a"), _svc("svc_b")])
