"""Unit tests for async background Composio toolkit pre-warming."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.endpoints.conversations import (
    get_conversation_endpoint,
    get_conversations_endpoint,
)
from app.api.v1.endpoints.integrations.config import get_my_integrations_endpoint
from app.constants.integrations import MANAGED_BY_COMPOSIO, IntegrationStatus
from app.models.chat_models import ConversationSource
from app.models.conversation_frame_models import StateFrame
from app.models.conversation_log_models import DisplayState
from app.models.conversation_models import ConversationListResponse, LoadedConversation
from app.models.mcp_config import ComposioConfig, SubAgentConfig
from app.models.oauth_models import OAuthIntegration
from app.models.subagent_models import Subagent
from app.models.user_models import AuthenticatedUser
from app.schemas.integrations.responses import MyIntegrationItem, MyIntegrationsResponse
from app.services.integrations import toolkit_warmup
from app.services.integrations.toolkit_warmup import (
    WARMUP_CONCURRENCY,
    WARMUP_COOLDOWN_SECONDS,
    WarmupStats,
    schedule_user_toolkit_warmup,
    warm_user_toolkits,
)
from app.services.providers.provider_credentials_service import ProviderConfig
from app.utils.exceptions import ProviderNotConfiguredError
from shared.py.wide_events import log_context

pytestmark = pytest.mark.unit


def _reset_warmup_state() -> None:
    toolkit_warmup._inflight_users.clear()
    toolkit_warmup._inflight_toolkits.clear()
    toolkit_warmup._last_warmed_at.clear()
    toolkit_warmup._loop_semaphores.clear()


@pytest.fixture(autouse=True)
def _clean_warmup_state():
    """Reset module-level warmup tracking around every test."""
    _reset_warmup_state()
    yield
    _reset_warmup_state()


def _make_composio_pair(
    integration_id: str,
    toolkit: str,
    *,
    available: bool = True,
) -> tuple[Subagent, OAuthIntegration]:
    """Build a matching Composio Subagent and OAuthIntegration fixture."""
    subagent_cfg = SubAgentConfig(
        has_subagent=True,
        agent_name=f"{integration_id}_agent",
        tool_space=integration_id,
        domain=integration_id,
        capabilities=f"{integration_id} capabilities",
        use_cases=f"{integration_id} use cases",
        system_prompt=f"{integration_id} prompt",
    )
    composio_cfg = ComposioConfig(auth_config_id=f"ac_{integration_id}", toolkit=toolkit)
    subagent = Subagent(
        id=integration_id,
        name=integration_id.title(),
        provider=integration_id,
        managed_by=MANAGED_BY_COMPOSIO,
        config=subagent_cfg,
        available=available,
    )
    integration = OAuthIntegration(
        id=integration_id,
        name=integration_id.title(),
        description=f"{integration_id} integration",
        category="productivity",
        provider=integration_id,
        managed_by=MANAGED_BY_COMPOSIO,
        available=available,
        composio_config=composio_cfg,
        subagent_config=subagent_cfg,
    )
    return subagent, integration


def _make_fake_registry(pre_registered: set[str] | None = None) -> MagicMock:
    """Build a minimal ToolRegistry double tracking registered category names."""
    registered = set(pre_registered or set())
    registry = MagicMock()
    registry._registered = registered
    registry.get_category.side_effect = lambda name: (
        SimpleNamespace(name=name) if name in registered else None
    )
    return registry


def _configured_composio() -> ProviderConfig:
    """Return a usable Composio ProviderConfig."""
    return ProviderConfig(api_key="test-composio-key")


class TestWarmUserToolkits:
    """Tests for warm_user_toolkits registration, filtering, concurrency, and isolation."""

    async def test_warms_only_unregistered_connected_composio_toolkits(self):
        """Warms unregistered Composio toolkits and skips already-warm or non-Composio ones."""
        gmail_sa, gmail_int = _make_composio_pair("gmail", "GMAIL")
        notion_sa, notion_int = _make_composio_pair("notion", "NOTION")
        disabled_sa, disabled_int = _make_composio_pair("slack", "SLACK", available=False)
        internal_sa = Subagent(
            id="todos",
            name="Todos",
            provider="todos",
            managed_by="internal",
            config=SubAgentConfig(
                has_subagent=True,
                agent_name="todos_agent",
                tool_space="todos",
                domain="todos",
                capabilities="todos",
                use_cases="todos",
                system_prompt="todos",
            ),
            available=True,
        )
        subagents = {
            "gmail": gmail_sa,
            "notion": notion_sa,
            "slack": disabled_sa,
            "todos": internal_sa,
        }
        integrations = {"gmail": gmail_int, "notion": notion_int, "slack": disabled_int}
        registry = _make_fake_registry(pre_registered={"NOTION"})
        registered_calls: list[str] = []

        async def _fake_register(sa: Subagent, reg: MagicMock) -> str:
            composio_cfg = integrations[sa.id].composio_config
            assert composio_cfg is not None
            toolkit = composio_cfg.toolkit
            registered_calls.append(toolkit)
            reg._registered.add(toolkit)
            return toolkit

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(
                toolkit_warmup,
                "get_live_connected_integration_ids",
                new_callable=AsyncMock,
                return_value={"gmail", "notion", "slack", "todos", "custom_mcp_1"},
            ),
            patch.object(
                toolkit_warmup,
                "get_subagent_by_id",
                side_effect=lambda iid: subagents.get(iid.lower()),
            ),
            patch.object(
                toolkit_warmup,
                "get_integration_by_id",
                side_effect=lambda iid: integrations.get(iid.lower()),
            ),
            patch.object(
                toolkit_warmup,
                "get_tool_registry",
                new_callable=AsyncMock,
                return_value=registry,
            ),
            patch.object(
                toolkit_warmup,
                "register_composio_subagent_tools",
                side_effect=_fake_register,
            ),
        ):
            async with log_context("test_warmup"):
                stats = await warm_user_toolkits("user-1")
                recorded = dict(toolkit_warmup.log.get())

        assert registered_calls == ["GMAIL"]
        assert stats.warmed == 1
        assert stats.skipped == 1
        assert stats.failed == 0
        assert stats.duration_ms >= 0.0
        assert recorded["toolkit_warmup"]["warmed"] == 1
        assert recorded["toolkit_warmup"]["skipped"] == 1
        assert recorded["toolkit_warmup"]["failed"] == 0
        assert recorded["toolkit_warmup"]["duration_ms"] == stats.duration_ms

    async def test_deduplicates_alias_ids_mapping_to_same_toolkit(self):
        """Duplicate aliases for one toolkit trigger only one registration call."""
        gmail_sa, gmail_int = _make_composio_pair("gmail", "GMAIL")
        registry = _make_fake_registry()
        register_mock = AsyncMock(return_value="GMAIL")

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(toolkit_warmup, "get_subagent_by_id", return_value=gmail_sa),
            patch.object(toolkit_warmup, "get_integration_by_id", return_value=gmail_int),
            patch.object(
                toolkit_warmup, "get_tool_registry", new_callable=AsyncMock, return_value=registry
            ),
            patch.object(toolkit_warmup, "register_composio_subagent_tools", register_mock),
        ):
            stats = await warm_user_toolkits(
                "user-1",
                connected_integration_ids=["gmail", "GMAIL"],
            )

        assert register_mock.await_count == 1
        assert stats.warmed == 1
        assert stats.skipped == 0

    async def test_enforces_bounded_concurrency(self):
        """Registration runs concurrently up to WARMUP_CONCURRENCY and never exceeds it."""
        pairs = [_make_composio_pair(f"app_{idx}", f"APP_{idx}") for idx in range(8)]
        subagents = {sa.id: sa for sa, _ in pairs}
        integrations = {integ.id: integ for _, integ in pairs}
        registry = _make_fake_registry()

        active = 0
        max_active = 0

        async def _slow_register(sa: Subagent, reg: MagicMock) -> str:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            try:
                await asyncio.sleep(0.02)
                composio_cfg = integrations[sa.id].composio_config
                assert composio_cfg is not None
                toolkit = composio_cfg.toolkit
                reg._registered.add(toolkit)
                return toolkit
            finally:
                active -= 1

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(
                toolkit_warmup,
                "get_subagent_by_id",
                side_effect=lambda iid: subagents.get(iid),
            ),
            patch.object(
                toolkit_warmup,
                "get_integration_by_id",
                side_effect=lambda iid: integrations.get(iid),
            ),
            patch.object(
                toolkit_warmup, "get_tool_registry", new_callable=AsyncMock, return_value=registry
            ),
            patch.object(
                toolkit_warmup, "register_composio_subagent_tools", side_effect=_slow_register
            ),
        ):
            stats = await warm_user_toolkits("user-1", connected_integration_ids=list(subagents))

        assert stats.warmed == 8
        assert stats.failed == 0
        assert max_active == WARMUP_CONCURRENCY

    async def test_isolates_per_toolkit_failure(self):
        """A single failing toolkit logs a warning without aborting other toolkits."""
        gmail_sa, gmail_int = _make_composio_pair("gmail", "GMAIL")
        notion_sa, notion_int = _make_composio_pair("notion", "NOTION")
        subagents = {"gmail": gmail_sa, "notion": notion_sa}
        integrations = {"gmail": gmail_int, "notion": notion_int}
        registry = _make_fake_registry()

        async def _flaky_register(sa: Subagent, reg: MagicMock) -> str:
            if sa.id == "gmail":
                raise RuntimeError("composio 503")
            reg._registered.add("NOTION")
            return "NOTION"

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(
                toolkit_warmup,
                "get_subagent_by_id",
                side_effect=lambda iid: subagents.get(iid),
            ),
            patch.object(
                toolkit_warmup,
                "get_integration_by_id",
                side_effect=lambda iid: integrations.get(iid),
            ),
            patch.object(
                toolkit_warmup, "get_tool_registry", new_callable=AsyncMock, return_value=registry
            ),
            patch.object(
                toolkit_warmup, "register_composio_subagent_tools", side_effect=_flaky_register
            ),
            patch.object(toolkit_warmup.log, "warning") as mock_warning,
        ):
            stats = await warm_user_toolkits(
                "user-1",
                connected_integration_ids=["gmail", "notion"],
            )

        assert stats.warmed == 1
        assert stats.failed == 1
        assert "NOTION" in registry._registered
        mock_warning.assert_called_once()
        assert mock_warning.call_args.kwargs["error_type"] == "RuntimeError"
        assert mock_warning.call_args.kwargs["toolkit"] == "GMAIL"

    async def test_skips_concurrent_cross_user_registration_of_same_toolkit(self):
        """Two users warming the same toolkit concurrently register it only once."""
        gmail_sa, gmail_int = _make_composio_pair("gmail", "GMAIL")
        registry = _make_fake_registry()
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def _blocking_register(_sa: Subagent, reg: MagicMock) -> str:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            reg._registered.add("GMAIL")
            return "GMAIL"

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(toolkit_warmup, "get_subagent_by_id", return_value=gmail_sa),
            patch.object(toolkit_warmup, "get_integration_by_id", return_value=gmail_int),
            patch.object(
                toolkit_warmup, "get_tool_registry", new_callable=AsyncMock, return_value=registry
            ),
            patch.object(
                toolkit_warmup, "register_composio_subagent_tools", side_effect=_blocking_register
            ),
        ):
            first = asyncio.create_task(
                warm_user_toolkits("user-a", connected_integration_ids=["gmail"])
            )
            await started.wait()
            second_stats = await warm_user_toolkits("user-b", connected_integration_ids=["gmail"])
            release.set()
            first_stats = await first

        assert calls == 1
        assert first_stats.warmed == 1
        assert second_stats.warmed == 0
        assert second_stats.skipped == 1

    async def test_skips_when_sim_mode_or_composio_unconfigured(self):
        """Returns zero counts without touching status or registry in sim or unconfigured mode."""
        status_mock = AsyncMock()
        registry_mock = AsyncMock()

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", True),
            patch.object(toolkit_warmup, "get_live_connected_integration_ids", status_mock),
            patch.object(toolkit_warmup, "get_tool_registry", registry_mock),
        ):
            sim_stats = await warm_user_toolkits("user-1")

        assert sim_stats == WarmupStats()
        status_mock.assert_not_awaited()
        registry_mock.assert_not_awaited()

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch.object(toolkit_warmup, "get_live_connected_integration_ids", status_mock),
            patch.object(toolkit_warmup, "get_tool_registry", registry_mock),
        ):
            unconfigured_stats = await warm_user_toolkits("user-1")

        assert unconfigured_stats == WarmupStats()
        status_mock.assert_not_awaited()
        registry_mock.assert_not_awaited()

    async def test_provider_not_configured_during_register_counts_as_skipped(self):
        """ProviderNotConfiguredError raised mid-registration counts as skipped, not failed."""
        gmail_sa, gmail_int = _make_composio_pair("gmail", "GMAIL")
        registry = _make_fake_registry()

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(
                toolkit_warmup,
                "resolve_provider_config",
                new_callable=AsyncMock,
                return_value=_configured_composio(),
            ),
            patch.object(toolkit_warmup, "get_subagent_by_id", return_value=gmail_sa),
            patch.object(toolkit_warmup, "get_integration_by_id", return_value=gmail_int),
            patch.object(
                toolkit_warmup, "get_tool_registry", new_callable=AsyncMock, return_value=registry
            ),
            patch.object(
                toolkit_warmup,
                "register_composio_subagent_tools",
                new_callable=AsyncMock,
                side_effect=ProviderNotConfiguredError("no key"),
            ),
        ):
            stats = await warm_user_toolkits("user-1", connected_integration_ids=["gmail"])

        assert stats.warmed == 0
        assert stats.skipped == 1
        assert stats.failed == 0


class TestScheduleUserToolkitWarmup:
    """Tests for fire-and-forget scheduling, dedupe, cooldown, LRU bounds, and gating."""

    async def test_dedupes_inflight_and_enforces_cooldown_until_expiry(self):
        """Second call while inflight or inside cooldown is skipped; expired cooldown re-runs."""
        started = asyncio.Event()
        release = asyncio.Event()
        runs = 0
        now = 1000.0

        async def _fake_warm(_user_id: str, **_kwargs: object) -> WarmupStats:
            nonlocal runs
            runs += 1
            started.set()
            await release.wait()
            return WarmupStats(warmed=1)

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(toolkit_warmup, "_composio_may_be_configured", return_value=True),
            patch.object(toolkit_warmup, "warm_user_toolkits", side_effect=_fake_warm),
            patch.object(toolkit_warmup.time, "monotonic", side_effect=lambda: now),
        ):
            assert schedule_user_toolkit_warmup("user-1") is True
            await started.wait()
            assert schedule_user_toolkit_warmup("user-1") is False

            release.set()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert runs == 1

            # Still inside cooldown window.
            now += WARMUP_COOLDOWN_SECONDS - 1.0
            assert schedule_user_toolkit_warmup("user-1") is False

            # Past cooldown window: schedules a fresh run.
            now += 2.0
            started.clear()
            assert schedule_user_toolkit_warmup("user-1") is True
            await started.wait()
            await asyncio.sleep(0)
            assert runs == 2

    async def test_outer_failure_clears_inflight_without_stamping_cooldown(self):
        """An outer error logs a warning, clears inflight, and allows immediate retry."""
        attempts = 0

        async def _flaky_warm(_user_id: str, **_kwargs: object) -> WarmupStats:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("redis unavailable")
            return WarmupStats(warmed=1)

        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(toolkit_warmup, "_composio_may_be_configured", return_value=True),
            patch.object(toolkit_warmup, "warm_user_toolkits", side_effect=_flaky_warm),
            patch.object(toolkit_warmup.log, "warning") as mock_warning,
        ):
            assert schedule_user_toolkit_warmup("user-1") is True
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert attempts == 1
            mock_warning.assert_called_once()
            assert mock_warning.call_args.kwargs["error_type"] == "RuntimeError"

            # Cooldown was not stamped on abort, so retry schedules immediately.
            assert schedule_user_toolkit_warmup("user-1") is True
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert attempts == 2

    def test_skips_cleanly_without_running_event_loop(self):
        """Calling outside an event loop returns False without raising."""
        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", False),
            patch.object(toolkit_warmup, "_composio_may_be_configured", return_value=True),
        ):
            assert schedule_user_toolkit_warmup("user-1") is False

    async def test_skips_when_sim_mode_or_composio_unconfigured(self):
        """Does not spawn a task in sim mode or when Composio has no configured key."""
        with (
            patch.object(toolkit_warmup.settings, "GAIA_SIM_MODE", True),
            patch.object(toolkit_warmup, "spawn_logged_task") as mock_spawn,
        ):
            assert schedule_user_toolkit_warmup("user-1") is False
            mock_spawn.assert_not_called()

        fake_settings = SimpleNamespace(
            GAIA_SIM_MODE=False,
            deployment=SimpleNamespace(runtime_credentials=False),
        )
        with (
            patch.object(toolkit_warmup, "settings", fake_settings),
            patch.object(toolkit_warmup, "resolved_config", return_value=None),
            patch.object(toolkit_warmup, "spawn_logged_task") as mock_spawn,
        ):
            assert schedule_user_toolkit_warmup("user-1") is False
            mock_spawn.assert_not_called()

    def test_lru_tracking_caps_memory_at_max_tracked_users(self):
        """Recording more users than the cap evicts the oldest entries."""
        with patch.object(toolkit_warmup, "MAX_TRACKED_USERS", 3):
            toolkit_warmup._record_warmed("u1", 1.0)
            toolkit_warmup._record_warmed("u2", 2.0)
            toolkit_warmup._record_warmed("u3", 3.0)
            # Touch u1 so u2 becomes the oldest.
            assert toolkit_warmup._in_cooldown("u1", 4.0) is True
            toolkit_warmup._record_warmed("u4", 5.0)

        assert list(toolkit_warmup._last_warmed_at.keys()) == ["u3", "u1", "u4"]


class TestBootstrapEndpointHooks:
    """Tests verifying session bootstrap endpoints schedule non-blocking warmup."""

    async def test_integrations_me_schedules_warmup_for_connected_items(self):
        """GET /integrations/me forwards only connected integration ids to warmup."""
        response = MyIntegrationsResponse(
            integrations=[
                MyIntegrationItem(
                    id="gmail",
                    name="Gmail",
                    description="Email",
                    category="communication",
                    source="platform",
                    managed_by="composio",
                    status=IntegrationStatus.CONNECTED,
                ),
                MyIntegrationItem(
                    id="notion",
                    name="Notion",
                    description="Docs",
                    category="productivity",
                    source="platform",
                    managed_by="composio",
                    status="not_connected",
                ),
            ],
            total=2,
        )
        with (
            patch(
                "app.api.v1.endpoints.integrations.config.get_my_integrations",
                new_callable=AsyncMock,
                return_value=response,
            ),
            patch(
                "app.api.v1.endpoints.integrations.config.schedule_user_toolkit_warmup"
            ) as mock_schedule,
        ):
            result = await get_my_integrations_endpoint(user_id="user-1")

        assert result is response
        mock_schedule.assert_called_once_with(
            "user-1",
            connected_integration_ids=["gmail"],
        )

    async def test_conversation_list_and_get_schedule_warmup(self):
        """Conversation bootstrap endpoints trigger background warmup for the user."""
        user = AuthenticatedUser(user_id="user-1", email="u@example.com")
        list_response = ConversationListResponse(
            conversations=[], total=0, page=1, limit=10, total_pages=0
        )
        loaded = LoadedConversation(
            conversation_id="conv-1",
            user_id="user-1",
            description="Test",
            source=ConversationSource.WEB,
            state=StateFrame(head=0, display=DisplayState.IDLE, work=()),
            items=[],
            has_older=False,
        )

        with (
            patch(
                "app.api.v1.endpoints.conversations.get_conversations",
                new_callable=AsyncMock,
                return_value=list_response,
            ),
            patch(
                "app.api.v1.endpoints.conversations.get_conversation",
                new_callable=AsyncMock,
                return_value=loaded,
            ),
            patch("app.api.v1.endpoints.conversations.schedule_user_toolkit_warmup") as mock_sched,
        ):
            assert await get_conversations_endpoint(user=user) is list_response
            assert await get_conversation_endpoint("conv-1", user=user) is loaded

        assert mock_sched.call_count == 2
        mock_sched.assert_any_call("user-1")
