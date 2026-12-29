"""unified_startup wiring: a blocking boot honors each provider's declared strategy.

The lazy-provider auto-initializer runs as a blocking startup service. It must run
strict (so an ERROR-strategy provider that fails to initialize propagates) AND be
marked required (so that failure reaches _process_results instead of being logged
and swallowed). Together that turns a provider declared ERROR to fail loud — e.g.
tool_registry — into a boot abort rather than a server that comes up broken and
500s the first request. These pin that wiring; the strategy semantics themselves
live in test_lazy_loader.py.

The blocking path runs under ENABLE_LAZY_LOADING (the test default); the
non-blocking path is pinned separately by TestServicesReady.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import ExitStack
import gc
import signal
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.constants.startup import PROD_PROVIDER_WARMUP_CONCURRENCY
from app.core import provider_registration
from app.core.lazy_loader import providers
from app.core.provider_registration import unified_shutdown, unified_startup
from app.db.redis import redis_cache
from app.helpers.lifespan_helpers import StartupService
from app.services.mcp.credential_cipher import CredentialKeyConfigError
from app.services.todos.desk_mail_buckets import desk_bucketed_views
from app.utils.concurrency import reset_captured_loop
from shared.py.wide_events import spawn_logged_task
from tests.helpers import captured_wide_event, last_await

_MOD = "app.core.provider_registration"

# Eager services unified_startup runs before the auto-initializer; all stubbed to
# succeed so the only variable under test is the auto-initializer itself.
_EAGER_ENTRYPOINTS = (
    "register_lazy_providers",
    "init_reminder_service",
    "init_workflow_service",
    "init_system_subtree",
    "load_integration_catalogue",
    "warmup_tools_cache",
    "init_websocket_broadcast_listener",
    "resync_stale_user_workspaces",
)


@pytest.fixture(autouse=True)
def _release_captured_loop() -> Iterator[None]:
    """Forget the server loop unified_startup captures; it is this test's loop, closed after it."""
    yield
    reset_captured_loop()


@pytest.fixture
def auto_init_spy(credential_key: None) -> Iterator[AsyncMock]:
    """Stub every eager startup service to succeed; yield the auto-initializer spy."""
    spy = AsyncMock(return_value=None)
    with ExitStack() as stack:
        stack.enter_context(patch.object(provider_registration, "register_lazy_providers"))
        for name in _EAGER_ENTRYPOINTS:
            if name == "register_lazy_providers":
                continue
            stack.enter_context(patch.object(provider_registration, name, AsyncMock()))
        # redis_cache and providers are objects; patch their methods.
        stack.enter_context(patch.object(redis_cache, "verify_connection", AsyncMock()))
        stack.enter_context(patch.object(providers, "aget", AsyncMock(return_value=None)))
        stack.enter_context(patch.object(providers, "initialize_auto_providers", spy))
        yield spy


async def test_startup_installs_the_desk_bucketer_for_a_todo_runs_own_fetch(
    auto_init_spy: AsyncMock,
) -> None:
    with patch(f"{_MOD}.install_fetched_mail_bucketer") as install:
        await unified_startup()

    install.assert_called_once_with(desk_bucketed_views)


class TestBootRegistersTheProviders:
    async def test_startup_registers_the_lazy_providers_once(
        self, auto_init_spy: AsyncMock
    ) -> None:
        await unified_startup()

        registered = provider_registration.register_lazy_providers
        assert isinstance(registered, MagicMock)
        registered.assert_called_once_with()


class TestBlockingStartupHonorsStrategy:
    async def test_the_auto_initializer_runs_strict(self, auto_init_spy: AsyncMock) -> None:
        await unified_startup()

        auto_init_spy.assert_awaited_once()
        assert last_await(auto_init_spy).kwargs.get("strict") is True, (
            "blocking startup must run auto-init strict so ERROR providers fail loud"
        )

    async def test_an_error_provider_failure_aborts_the_boot(
        self, auto_init_spy: AsyncMock
    ) -> None:
        # strict auto-init raises RuntimeError when an ERROR-strategy provider fails.
        # The service is marked required, so that must abort startup — not be swallowed.
        auto_init_spy.side_effect = RuntimeError("Auto-initialization failed for: tool_registry")

        with pytest.raises(RuntimeError, match="^startup failed$"):
            await unified_startup()

    async def test_a_best_effort_service_failing_still_boots(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Counterpart: a non-required service failing must NOT abort — proving the
        # abort in the test above comes from required=True, not from any failure.
        boom: Any = AsyncMock(side_effect=RuntimeError("juicefs down"))
        monkeypatch.setattr(provider_registration, "init_system_subtree", boom)

        await unified_startup()  # must not raise

        auto_init_spy.assert_awaited_once()


class TestBootRequiresTheIntegrationCatalogue:
    async def test_the_catalogue_failing_to_load_aborts_the_boot_by_name(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            provider_registration,
            "load_integration_catalogue",
            AsyncMock(side_effect=RuntimeError("database down")),
        )

        with pytest.raises(RuntimeError, match="^startup failed$") as raised:
            await unified_startup()

        assert str(raised.value.__cause__) == (
            "Failed to initialize required services: ['integration_catalogue']"
        )


class TestBootRefusesAMalformedCredentialKey:
    async def test_a_key_of_the_wrong_size_aborts_the_boot_naming_its_setting(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "MCP_ENCRYPTION_KEY", "c2hvcnQ=")

        with pytest.raises(CredentialKeyConfigError, match="MCP_ENCRYPTION_KEY"):
            await unified_startup()

        auto_init_spy.assert_not_awaited()


class TestBootRefusesAnUnusableBlobStore:
    async def test_the_blob_store_check_failing_aborts_before_any_service(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = RuntimeError("blob volume not writable")
        monkeypatch.setattr(
            provider_registration,
            "ensure_blob_store_ready",
            AsyncMock(side_effect=refused),
        )

        with pytest.raises(RuntimeError) as raised:
            await unified_startup()

        assert raised.value is refused
        auto_init_spy.assert_not_awaited()


class TestStartupRegistersTheBroadcastListener:
    async def test_the_process_subscribes_to_the_broadcast_fanout(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The process holds user WebSockets, so it registers the Redis broadcast
        # listener — func + name + required exactly, or a replica silently stops
        # delivering pushes.
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", True)
        listener = AsyncMock()
        monkeypatch.setattr(provider_registration, "init_websocket_broadcast_listener", listener)
        monkeypatch.setattr(provider_registration, "resync_stale_user_workspaces", AsyncMock())
        monkeypatch.setattr(provider_registration, "spawn_logged_task", lambda *a, **k: None)

        real = StartupService
        seen: list[tuple] = []

        def _spy(func, name, required):
            seen.append((func, name, required))
            return real(func, name, required)

        monkeypatch.setattr(provider_registration, "StartupService", _spy)

        await unified_startup()

        entries = [(f, n, r) for (f, n, r) in seen if f is listener]
        assert len(entries) == 1
        _func, name, required = entries[0]
        assert name == "websocket_broadcast_listener"
        assert required is True


_CLOSERS = (
    "close_postgresql_async",
    "close_reminder_scheduler",
    "close_workflow_scheduler",
    "close_checkpointer_manager",
    "close_mcp_client_pool",
    "close_langfuse",
    "close_websocket_async",
)


_CLOSER_SERVICE_NAMES = {
    "close_postgresql_async": "postgresql",
    "close_reminder_scheduler": "reminder_scheduler",
    "close_workflow_scheduler": "workflow_scheduler",
    "close_checkpointer_manager": "checkpointer_manager",
    "close_mcp_client_pool": "mcp_client_pool",
    "close_langfuse": "langfuse",
    "close_websocket_async": "websocket",
}


@pytest.fixture
def closers() -> Iterator[dict[str, AsyncMock]]:
    with ExitStack() as stack:
        # earlier startup tests leave their stubbed warmup tasks registered
        stack.enter_context(patch(f"{_MOD}._background_tasks", []))
        yield {
            name: stack.enter_context(patch(f"{_MOD}.{name}", new_callable=AsyncMock))
            for name in _CLOSERS
        }


class TestShutdownClosesWhatStartupOpened:
    async def test_every_service_is_closed_once(self, closers: dict[str, AsyncMock]) -> None:
        await unified_shutdown()

        closed = {name: closer.await_count for name, closer in closers.items()}
        assert closed == dict.fromkeys(_CLOSERS, 1)

    async def test_a_closer_that_fails_is_named_and_the_rest_still_close(
        self, closers: dict[str, AsyncMock]
    ) -> None:
        closers["close_langfuse"].side_effect = RuntimeError("export failed")

        async with captured_wide_event() as event:
            await unified_shutdown()

        assert event["errors"] == [
            {
                "msg": f"{LogTag.STARTUP} Error during service shutdown",
                "service_name": "langfuse",
                "error_type": "RuntimeError",
            }
        ]
        assert closers["close_websocket_async"].await_count == 1

    @pytest.mark.parametrize(("closer_name", "service_name"), list(_CLOSER_SERVICE_NAMES.items()))
    async def test_each_failing_closer_is_reported_under_its_service_name(
        self, closers: dict[str, AsyncMock], closer_name: str, service_name: str
    ) -> None:
        closers[closer_name].side_effect = RuntimeError("boom")

        async with captured_wide_event() as event:
            await unified_shutdown()

        assert [error["service_name"] for error in event["errors"]] == [service_name]


class TestStartupResync:
    async def test_background_work_off_does_not_resync_user_workspaces(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "BACKGROUND_WORK", False)
        resync = AsyncMock()
        monkeypatch.setattr(provider_registration, "resync_stale_user_workspaces", resync)
        spawn = MagicMock()
        monkeypatch.setattr(provider_registration, "spawn_logged_task", spawn)

        await unified_startup()

        assert [call.args[0] for call in spawn.call_args_list] == ["tools_cache_warmup"]
        resync.assert_not_called()


class TestLocalSandboxImage:
    async def test_a_self_host_with_local_code_builds_the_image_at_boot(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "BACKGROUND_WORK", False)
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "LOCAL_CODE_SANDBOX", True)
        monkeypatch.setattr(provider_registration, "ensure_blob_store_ready", AsyncMock())
        built = asyncio.Event()

        async def build() -> None:
            built.set()

        monkeypatch.setattr(provider_registration, "warm_local_sandbox_image", build)
        spawn = MagicMock(side_effect=provider_registration.spawn_logged_task)
        monkeypatch.setattr(provider_registration, "spawn_logged_task", spawn)

        await unified_startup()

        await asyncio.wait_for(built.wait(), timeout=5)
        # A failed build is logged under its task's name.
        assert "local_sandbox_image" in [call.args[0] for call in spawn.call_args_list]


@pytest.fixture
def nothing_frozen() -> Iterator[None]:
    """Start with no frozen objects, and leave none behind for later tests."""
    gc.unfreeze()
    yield
    gc.unfreeze()


@pytest.mark.usefixtures("nothing_frozen")
class TestStartupLeavesGarbageCollection:
    """A full collection over everything startup built stalled every reply for half a second."""

    async def test_after_a_blocking_boot(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        trimmed = MagicMock(return_value=True)
        monkeypatch.setattr(provider_registration, "return_freed_memory", trimmed)

        await unified_startup()

        assert gc.get_freeze_count() > 0
        trimmed.assert_called_once_with()

    async def test_after_the_background_warmup_of_a_non_blocking_boot(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", False)
        monkeypatch.setattr(provider_registration, "_background_tasks", [])
        frozen_at_warmup: list[int] = []

        async def _warmup(**_: object) -> None:
            frozen_at_warmup.append(gc.get_freeze_count())

        monkeypatch.setattr(providers, "warmup_all", _warmup)

        await unified_startup()
        await asyncio.gather(*provider_registration._background_tasks)

        assert frozen_at_warmup == [0]
        assert gc.get_freeze_count() > 0


class TestServicesReady:
    """Background jobs wait on this event, so it is set only once the required services are up."""

    async def test_a_blocking_boot_returns_it_already_set(self, auto_init_spy: AsyncMock) -> None:
        services_ready = await unified_startup()

        assert services_ready.is_set()

    async def test_a_non_blocking_boot_sets_it_after_the_background_init(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", False)
        monkeypatch.setattr(provider_registration, "_background_tasks", [])
        reminders_up = asyncio.Event()

        async def _slow_reminders() -> None:
            await reminders_up.wait()

        monkeypatch.setattr(provider_registration, "init_reminder_service", _slow_reminders)
        monkeypatch.setattr(providers, "warmup_all", AsyncMock())

        services_ready = await unified_startup()
        await asyncio.sleep(0)
        assert not services_ready.is_set()

        reminders_up.set()
        await asyncio.wait_for(services_ready.wait(), timeout=1)

    async def test_a_blocking_boot_does_not_wait_for_the_app_tools_to_be_indexed(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", True)
        monkeypatch.setattr(provider_registration, "_background_tasks", [])
        indexed = asyncio.Event()
        monkeypatch.setattr(provider_registration, "warmup_tools_cache", indexed.wait)

        services_ready = await asyncio.wait_for(unified_startup(), timeout=5)

        assert services_ready.is_set()
        assert not indexed.is_set()
        indexed.set()
        await asyncio.gather(*provider_registration._background_tasks)

    async def test_the_background_boot_warms_providers_without_failing_the_boot(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", False)
        monkeypatch.setattr(provider_registration, "_background_tasks", [])
        warmup = AsyncMock()
        monkeypatch.setattr(providers, "warmup_all", warmup)
        operations: list[str] = []

        def _recording_spawn(operation: str, coro: Any, **context: Any) -> asyncio.Task[Any]:
            operations.append(operation)
            return spawn_logged_task(operation, coro, **context)

        monkeypatch.setattr(f"{_MOD}.spawn_logged_task", _recording_spawn)

        services_ready = await unified_startup()
        await asyncio.gather(*provider_registration._background_tasks)

        assert services_ready.is_set()
        warmup.assert_awaited_once_with(concurrency=PROD_PROVIDER_WARMUP_CONCURRENCY, strict=False)
        assert operations == [
            "workspace_stale_resync",
            "tools_cache_warmup",
            "startup_warmup",
        ]

    async def test_a_required_service_failing_in_the_background_stops_the_process(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENABLE_LAZY_LOADING", False)
        monkeypatch.setattr(provider_registration, "_background_tasks", [])
        monkeypatch.setattr(
            provider_registration,
            "init_reminder_service",
            AsyncMock(side_effect=RuntimeError("down")),
        )
        warmup = AsyncMock()
        monkeypatch.setattr(providers, "warmup_all", warmup)

        with patch(f"{_MOD}.signal.raise_signal") as raised:
            services_ready = await unified_startup()
            await asyncio.gather(*provider_registration._background_tasks)

        raised.assert_called_once_with(signal.SIGTERM)
        assert not services_ready.is_set()
        warmup.assert_not_awaited()
