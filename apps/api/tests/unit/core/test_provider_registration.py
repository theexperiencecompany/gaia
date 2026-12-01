"""unified_startup wiring: a blocking boot honors each provider's declared strategy.

The lazy-provider auto-initializer runs as a blocking startup service. It must run
strict (so an ERROR-strategy provider that fails to initialize propagates) AND be
marked required (so that failure reaches _process_results instead of being logged
and swallowed). Together that turns a provider declared ERROR to fail loud — e.g.
tool_registry — into a boot abort rather than a server that comes up broken and
500s the first request. These pin that wiring; the strategy semantics themselves
live in test_lazy_loader.py.

The arq_worker context is used because it always takes the blocking path (the
main_app fast-start branch schedules warmup in the background instead).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack
from typing import Any, Literal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.core import provider_registration
from app.core.lazy_loader import providers
from app.core.provider_registration import unified_shutdown, unified_startup
from app.db.redis import redis_cache
from app.helpers.lifespan_helpers import StartupService
from app.services.envelope.kek import KekError
from app.services.todos.desk_mail_buckets import desk_bucketed_views
from app.utils.concurrency import reset_captured_loop
from app.utils.errors import UnmigratedConversationError
from tests.helpers import captured_wide_event

_MOD = "app.core.provider_registration"

# Eager services unified_startup runs before the auto-initializer; all stubbed to
# succeed so the only variable under test is the auto-initializer itself.
_EAGER_ENTRYPOINTS = (
    "register_lazy_providers",
    "init_mongodb_async",
    "init_reminder_service",
    "init_workflow_service",
    "init_system_subtree",
    "load_user_toolkits",
    "declare_outbound_topology_on_startup",
    "warmup_tools_cache",
    "refuse_unmigrated_conversations",
    "probe_kek",
)


@pytest.fixture(autouse=True)
def _release_captured_loop() -> Iterator[None]:
    """Forget the server loop unified_startup captures; it is this test's loop, closed after it."""
    yield
    reset_captured_loop()


@pytest.fixture
def auto_init_spy() -> Iterator[AsyncMock]:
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


@pytest.mark.parametrize("context", ["main_app", "arq_worker"])
async def test_startup_installs_the_desk_bucketer_for_a_todo_runs_own_fetch(
    auto_init_spy: AsyncMock, context: Literal["main_app", "arq_worker"]
) -> None:
    with patch(f"{_MOD}.install_fetched_mail_bucketer") as install:
        await unified_startup(context)

    install.assert_called_once_with(desk_bucketed_views)


class TestBootRegistersTheProvidersForItsContext:
    async def test_the_startup_context_reaches_the_registration(
        self, auto_init_spy: AsyncMock
    ) -> None:
        await unified_startup("arq_worker")

        registered = provider_registration.register_lazy_providers
        assert isinstance(registered, MagicMock)
        registered.assert_called_once_with("arq_worker")


class TestBlockingStartupHonorsStrategy:
    async def test_the_auto_initializer_runs_strict(self, auto_init_spy: AsyncMock) -> None:
        await unified_startup("arq_worker")

        auto_init_spy.assert_awaited_once()
        assert auto_init_spy.await_args.kwargs.get("strict") is True, (
            "blocking startup must run auto-init strict so ERROR providers fail loud"
        )

    async def test_an_error_provider_failure_aborts_the_boot(
        self, auto_init_spy: AsyncMock
    ) -> None:
        # strict auto-init raises RuntimeError when an ERROR-strategy provider fails.
        # The service is marked required, so that must abort startup — not be swallowed.
        auto_init_spy.side_effect = RuntimeError("Auto-initialization failed for: tool_registry")

        with pytest.raises(RuntimeError, match="arq_worker startup failed"):
            await unified_startup("arq_worker")

    async def test_a_best_effort_service_failing_still_boots(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Counterpart: a non-required service failing must NOT abort — proving the
        # abort in the test above comes from required=True, not from any failure.
        boom: Any = AsyncMock(side_effect=RuntimeError("juicefs down"))
        monkeypatch.setattr(provider_registration, "init_system_subtree", boom)

        await unified_startup("arq_worker")  # must not raise

        auto_init_spy.assert_awaited_once()


class TestBootRequiresTheInstanceToolkits:
    async def test_instance_toolkits_failing_to_load_aborts_the_boot_by_name(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            provider_registration,
            "load_instance_toolkits",
            AsyncMock(side_effect=RuntimeError("mongo down")),
        )

        with pytest.raises(RuntimeError, match="arq_worker startup failed") as raised:
            await unified_startup("arq_worker")

        assert str(raised.value.__cause__) == (
            "Failed to initialize required services: ['instance_toolkits']"
        )


class TestBootRequiresTheUserToolkits:
    async def test_user_toolkits_failing_to_load_aborts_the_boot_by_name(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            provider_registration,
            "load_user_toolkits",
            AsyncMock(side_effect=RuntimeError("mongo down")),
        )

        with pytest.raises(RuntimeError, match="arq_worker startup failed") as raised:
            await unified_startup("arq_worker")

        assert str(raised.value.__cause__) == (
            "Failed to initialize required services: ['user_toolkits']"
        )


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
            await unified_startup("arq_worker")

        assert raised.value is refused
        auto_init_spy.assert_not_awaited()


class TestBootRefusesAKekThatCannotWrap:
    async def test_a_kek_probe_failing_aborts_before_any_service(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = KekError("Infisical KMS refused the call (403)")
        monkeypatch.setattr(provider_registration, "probe_kek", AsyncMock(side_effect=refused))

        with pytest.raises(KekError) as raised:
            await unified_startup("main_app")

        assert raised.value is refused
        auto_init_spy.assert_not_awaited()


class TestMainAppRegistersTheBroadcastListener:
    async def test_only_the_web_app_subscribes_to_the_broadcast_fanout(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Only the web app holds user WebSockets, so only it registers the Redis
        # broadcast listener — and it must be func + name + required exactly, or a
        # replica silently stops delivering pushes.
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

        await unified_startup("main_app")

        entries = [(f, n, r) for (f, n, r) in seen if f is listener]
        assert len(entries) == 1
        _func, name, required = entries[0]
        assert name == "websocket_broadcast_listener"
        assert required is True

    async def test_the_worker_does_not_register_the_broadcast_listener(
        self, auto_init_spy: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        listener = AsyncMock()
        monkeypatch.setattr(provider_registration, "init_websocket_broadcast_listener", listener)
        real = StartupService
        seen: list[tuple] = []

        def _spy(func, name, required):
            seen.append((func, name, required))
            return real(func, name, required)

        monkeypatch.setattr(provider_registration, "StartupService", _spy)

        await unified_startup("arq_worker")

        assert [entry for entry in seen if entry[0] is listener] == []


@pytest.mark.parametrize("context", ["main_app", "arq_worker"])
async def test_a_conversation_still_in_the_old_shape_stops_the_boot_before_anything_serves(
    auto_init_spy: AsyncMock, context: Literal["main_app", "arq_worker"]
) -> None:
    refusal = UnmigratedConversationError(message="conversation c1 still holds messages")
    with (
        patch.object(
            provider_registration, "refuse_unmigrated_conversations", AsyncMock(side_effect=refusal)
        ),
        pytest.raises(UnmigratedConversationError),
    ):
        await unified_startup(context)

    auto_init_spy.assert_not_awaited()


_BASE_CLOSERS = (
    "close_postgresql_async",
    "close_reminder_scheduler",
    "close_workflow_scheduler",
    "close_checkpointer_manager",
    "close_mcp_client_pool",
    "close_langfuse",
    "close_publisher_async",
)
_WEBSOCKET_CLOSER = "close_websocket_async"


@pytest.fixture
def closers() -> Iterator[dict[str, AsyncMock]]:
    with ExitStack() as stack:
        # earlier startup tests leave their stubbed warmup tasks registered
        stack.enter_context(patch(f"{_MOD}._background_tasks", []))
        yield {
            name: stack.enter_context(patch(f"{_MOD}.{name}", new_callable=AsyncMock))
            for name in (*_BASE_CLOSERS, _WEBSOCKET_CLOSER)
        }


class TestShutdownClosesWhatItsContextOpened:
    @pytest.mark.parametrize(("context", "websocket_closes"), [("arq_worker", 0), ("main_app", 1)])
    async def test_every_service_of_the_context_is_closed_once(
        self,
        closers: dict[str, AsyncMock],
        context: Literal["main_app", "arq_worker"],
        websocket_closes: int,
    ) -> None:
        await unified_shutdown(context)

        closed = {name: closer.await_count for name, closer in closers.items()}
        assert closed == {**dict.fromkeys(_BASE_CLOSERS, 1), _WEBSOCKET_CLOSER: websocket_closes}

    async def test_a_closer_that_fails_is_named_and_the_rest_still_close(
        self, closers: dict[str, AsyncMock]
    ) -> None:
        closers["close_langfuse"].side_effect = RuntimeError("export failed")

        async with captured_wide_event() as event:
            await unified_shutdown("arq_worker")

        assert event["errors"] == [
            {
                "msg": f"{LogTag.STARTUP} Error during service shutdown",
                "context": "arq_worker",
                "service_name": "langfuse",
                "error_type": "RuntimeError",
            }
        ]
        assert closers["close_publisher_async"].await_count == 1
