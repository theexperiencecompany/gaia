"""purge_retired_integrations on real Postgres: what a retired id leaves behind, and what it never touches."""

from __future__ import annotations

import argparse
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser

from app.config.oauth_config import (
    OAUTH_INTEGRATIONS,
    get_integration_by_id,
    set_user_toolkit_integrations,
)
from app.constants.catalog import CATALOG_STORE_PROVIDER
from app.constants.integrations import IntegrationStatus
from app.core.lazy_loader import providers
from app.core.provider_registration import boot_process
from app.db.repositories.composio_toolkits import composio_toolkits_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.vector.catalog_store import CatalogStore
from app.models.composio_toolkit_models import ComposioToolkitDoc
from app.models.integration_models import Integration, StoredIntegrationTool
from app.scripts import purge_retired_integrations as script
from app.services.mcp.mcp_token_store import MCPTokenStore

pytestmark = pytest.mark.usefixtures("pg_engine")

RETIRED = "browserbase"
LIVE_ID = OAUTH_INTEGRATIONS[0].id
TOOLS = [StoredIntegrationTool(name="navigate", description="Open a page")]
U1 = "6812f0b3c9a14e2b7d5a9121"
U2 = "6812f0b3c9a14e2b7d5a9122"
U3 = "6812f0b3c9a14e2b7d5a9123"


@pytest.fixture(autouse=True)
async def _users(make_user: MakeUser) -> None:
    for user_id in (U1, U2, U3):
        await make_user(user_id)


@pytest.fixture(autouse=True)
def _clear_user_toolkits() -> Iterator[None]:
    yield
    set_user_toolkit_integrations([])


@pytest.fixture
def retired(make_integration: MakeIntegration) -> Callable[[str], Awaitable[None]]:
    """Return a maker of a platform row the catalogue no longer defines, with stored tools."""

    async def make(integration_id: str = RETIRED) -> None:
        await make_integration(integration_id)
        await integration_repository.store_tools(integration_id, TOOLS)

    return make


async def _custom_row(integration_id: str) -> None:
    await integration_repository.create(
        Integration.model_validate(
            {
                "integration_id": integration_id,
                "name": "Browserbase",
                "description": "Cloud browsers",
                "category": "developer",
                "managed_by": "mcp",
                "tools": TOOLS,
            }
        )
    )


async def _link(integration_id: str, *user_ids: str) -> None:
    for user_id in user_ids:
        await user_integration_repository.set_status(
            user_id, integration_id, status=IntegrationStatus.CONNECTED
        )


async def _count(engine: AsyncEngine, sql: str) -> int:
    async with engine.connect() as connection:
        return int((await connection.execute(text(sql))).scalar_one())


def _args(**overrides: object) -> argparse.Namespace:
    return argparse.Namespace(
        **{
            "apply": False,
            "retired_ids": [RETIRED],
            "dead_hosts": [],
            "moved_servers": [],
            **overrides,
        }
    )


Retire = Callable[[str], Awaitable[None]]


class TestPurgeRetiredIntegrations:
    async def test_a_dry_run_reports_and_deletes_nothing(
        self, retired: Retire, pg_engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await retired(RETIRED)
        await _link(RETIRED, U1, U2)

        await script._run(_args())

        assert await integration_repository.get_tools(RETIRED) == TOOLS
        assert await _count(pg_engine, "SELECT count(*) FROM user_integrations") == 2
        out = capsys.readouterr().out
        assert f"{RETIRED}: 2 user row(s)" in out
        assert out.endswith("\ndry run: nothing deleted. Re-run with --apply.\n")

    async def test_apply_deletes_the_row_and_what_names_it_and_a_second_run_finds_nothing(
        self, retired: Retire, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await retired(RETIRED)
        await _link(RETIRED, U1, U2)
        await _link(LIVE_ID, U1)

        await script._run(_args(apply=True))
        first = capsys.readouterr().out
        await script._run(_args(apply=True))

        assert "  row deleted: yes" in first
        assert await integration_repository.get_tools(RETIRED) == []
        assert await user_integration_repository.user_ids_with_integration(RETIRED) == []
        assert await user_integration_repository.user_ids_with_integration(LIVE_ID) == [U1]
        second = capsys.readouterr().out
        assert f"{RETIRED}: 0 user row(s)" in second
        assert "  row deleted: no" in second

    async def test_a_custom_integration_is_refused_and_nothing_is_deleted(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _custom_row("custom-one")
        await _custom_row("custom-two")
        await _link("custom-one", U1)

        with pytest.raises(ValueError) as refused:
            await script._run(_args(retired_ids=[RETIRED, "custom-one", "custom-two"], apply=True))

        assert str(refused.value) == (
            "custom integrations, not retired built-ins: custom-one, custom-two"
        )
        assert await integration_repository.get_tools("custom-one") == TOOLS
        assert await _count(pg_engine, "SELECT count(*) FROM user_integrations") == 1

    async def test_purge_never_deletes_a_custom_integration(self) -> None:
        await _custom_row(RETIRED)

        assert await script.purge(script.RetiredIntegration(RETIRED, [])) is False
        assert await integration_repository.get_tools(RETIRED) == TOOLS

    async def test_every_live_id_is_named_in_the_refusal(self) -> None:
        first, second = OAUTH_INTEGRATIONS[0].id, OAUTH_INTEGRATIONS[1].id

        with pytest.raises(ValueError) as refused:
            await script._run(_args(retired_ids=[first, RETIRED, second]))

        assert str(refused.value) == (
            f"still in OAUTH_INTEGRATIONS, not retired: {first}, {second}"
        )

    async def test_a_toolkit_a_user_added_is_live_and_refused(
        self, make_integration: MakeIntegration
    ) -> None:
        await composio_toolkits_repository.insert_if_absent(
            ComposioToolkitDoc(
                slug="splitwise",
                name="Splitwise",
                description="Split expenses",
                category="finance",
                auth_scheme="OAUTH2",
                auth_config_id="ac_1",
                created_by=U1,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        await make_integration("splitwise")
        await _link("splitwise", U1)

        with pytest.raises(ValueError, match="not retired: splitwise"):
            await script._run(_args(retired_ids=["splitwise"], apply=True))

        assert await user_integration_repository.user_ids_with_integration("splitwise") == [U1]

    async def test_apply_busts_the_per_user_and_global_tool_caches(
        self, retired: Retire, redis: Redis
    ) -> None:
        keys = [
            f"tools:user:{U1}:integration_capabilities",
            f"tool_namespaces:{U1}",
            "mcp:tools:all",
        ]
        for key in keys:
            await redis.set(key, "stale")
        await retired(RETIRED)
        await _link(RETIRED, U1)

        await script._run(_args(apply=True))

        assert [await redis.exists(key) for key in keys] == [0, 0, 0]


class TestRetiredRowReport:
    async def test_only_rows_outside_the_catalog_are_reported_with_their_users(
        self, retired: Retire
    ) -> None:
        await retired(RETIRED)
        await retired("~retired-last")
        await _link(RETIRED, U1, U2)
        await _link(LIVE_ID, U3)

        leftovers = await script.find_retired_rows()

        assert [(r.integration_id, sorted(r.user_ids)) for r in leftovers] == [
            (RETIRED, [U1, U2]),
            ("~retired-last", []),
        ]

    async def test_the_dry_run_lists_leftovers_beyond_the_ids_named(
        self, retired: Retire, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await retired(RETIRED)
        await retired("gone-too")
        await _link("gone-too", U1)

        await script._run(_args())

        assert await integration_repository.get_tools("gone-too") == TOOLS
        out = capsys.readouterr().out
        assert "platform rows outside OAUTH_INTEGRATIONS: 2" in out
        assert "gone-too: 1 user row(s)" in out


async def _catalog_pointer(engine: AsyncEngine, integration_id: str) -> None:
    """Index an integration's subagent pointer as the catalogue stores it, with a stand-in vector."""
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO catalog_embeddings (namespace, key, model, value, content_hash, embedding)"
                " VALUES ('subagents', :key, 'test-model', '{}'::jsonb, 'h', '[0.1, 0.2]')"
            ),
            {"key": integration_id},
        )


async def _custom_on(integration_id: str, server_url: str) -> None:
    await integration_repository.create(
        Integration.model_validate(
            {
                "integration_id": integration_id,
                "name": integration_id,
                "description": "A community server",
                "category": "developer",
                "managed_by": "mcp",
                "source": "custom",
                "created_by": U1,
                "mcp_config": {"server_url": server_url},
                "tools": TOOLS,
            }
        )
    )


class TestDeadHosts:
    @pytest.fixture(autouse=True)
    def _unseeded_catalog(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Boot for real, but swap the catalogue's boot seeding (it embeds every builtin tool) for a plain store."""

        def boot() -> None:
            boot_process()
            providers.register(name=CATALOG_STORE_PROVIDER, loader_func=CatalogStore)

        monkeypatch.setattr(script, "boot_process", boot)

    async def test_apply_removes_every_custom_integration_on_the_host_and_only_those(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _custom_on("on-smithery", "https://server.smithery.ai/@someone/search")
        await _custom_on("on-smithery-page", "https://smithery.ai/server/@someone/tasks")
        await _custom_on("lookalike", "https://notsmithery.ai/mcp")
        await _custom_on("elsewhere", "https://mcp.granola.ai/mcp")
        await _link("on-smithery", U1, U2)
        await _link("elsewhere", U3)
        for integration_id in ("on-smithery", "elsewhere"):
            await _catalog_pointer(pg_engine, integration_id)

        await script._run(_args(retired_ids=[], dead_hosts=["smithery.ai"], apply=True))

        assert await integration_repository.get_custom("on-smithery") is None
        assert await integration_repository.get_custom("on-smithery-page") is None
        assert await user_integration_repository.user_ids_with_integration("on-smithery") == []
        assert await integration_repository.get_custom("lookalike") is not None
        assert (
            await _count(
                pg_engine, "SELECT count(*) FROM catalog_embeddings WHERE key = 'on-smithery'"
            )
            == 0
        )
        assert (
            await _count(
                pg_engine, "SELECT count(*) FROM catalog_embeddings WHERE key = 'elsewhere'"
            )
            == 1
        )
        assert await user_integration_repository.user_ids_with_integration("elsewhere") == [U3]

    async def test_a_dry_run_names_them_and_removes_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await _custom_on("on-smithery", "https://server.smithery.ai/@someone/search")
        await _link("on-smithery", U1)

        await script._run(_args(retired_ids=[], dead_hosts=["smithery.ai"]))

        assert await integration_repository.get_custom("on-smithery") is not None
        assert "  on-smithery (on-smithery): 1 user row(s)" in capsys.readouterr().out


class TestMovedServers:
    @pytest.fixture(autouse=True)
    async def _built_ins(self) -> None:
        await integration_repository.register_platform(
            [get_integration_by_id("perplexity"), get_integration_by_id("context7")]
        )

    async def test_old_sign_ins_go_a_new_key_stays_and_a_rerun_changes_nothing(self) -> None:
        for integration_id in ("perplexity", "context7"):
            await _link(integration_id, U1)
            await MCPTokenStore(U1).store_oauth_tokens(integration_id, "old-smithery-token")
        await _link("perplexity", U2)
        await MCPTokenStore(U2).store_bearer_token("perplexity", "pplx-new-key")
        args = _args(retired_ids=[], moved_servers=["perplexity", "context7"], apply=True)

        await script._run(args)
        await MCPTokenStore(U1).store_bearer_token("perplexity", "pplx-reconnected")
        await user_integration_repository.set_status(
            U1, "perplexity", status=IntegrationStatus.CONNECTED
        )
        await script._run(args)

        assert await MCPTokenStore(U1).get_credential("context7") is None
        assert await user_integration_repository.is_connected(U1, "context7") is True
        assert await MCPTokenStore(U1).get_bearer_token("perplexity") == "pplx-reconnected"
        assert await user_integration_repository.is_connected(U1, "perplexity") is True
        assert await MCPTokenStore(U2).get_bearer_token("perplexity") == "pplx-new-key"
        assert await user_integration_repository.is_connected(U2, "perplexity") is True

    async def test_a_server_that_needs_a_key_asks_again(self) -> None:
        await _link("perplexity", U1)
        await MCPTokenStore(U1).store_oauth_tokens("perplexity", "old-smithery-token")

        await script._run(_args(retired_ids=[], moved_servers=["perplexity"], apply=True))

        assert await MCPTokenStore(U1).get_credential("perplexity") is None
        assert await user_integration_repository.is_expired(U1, "perplexity") is True

    async def test_a_custom_id_is_not_a_moved_built_in(self) -> None:
        with pytest.raises(ValueError, match="not a built-in MCP integration: custom-one"):
            await script.reset_moved_server("custom-one")
