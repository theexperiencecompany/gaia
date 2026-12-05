"""purge_retired_integrations on real Postgres: what a retired id leaves behind, and what it never touches."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.config.oauth_config import OAUTH_INTEGRATIONS, set_user_toolkit_integrations
from app.constants.integrations import IntegrationStatus
from app.db.repositories.composio_toolkits import composio_toolkits_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.models.composio_toolkit_models import ComposioToolkitDoc
from app.models.integration_models import Integration, StoredIntegrationTool
from app.scripts import purge_retired_integrations as script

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


async def _stub(integration_id: str = RETIRED) -> None:
    await integration_repository.store_tools(integration_id, TOOLS)


async def _full_row(integration_id: str = RETIRED) -> None:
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
    return argparse.Namespace(**{"apply": False, "retired_ids": [RETIRED], **overrides})


class TestPurgeRetiredIntegrations:
    async def test_a_dry_run_reports_and_deletes_nothing(
        self, pg_engine: AsyncEngine, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await _stub()
        await _link(RETIRED, U1, U2)

        await script._run(_args())

        assert await _count(pg_engine, "SELECT count(*) FROM integration_tools") == 1
        assert await _count(pg_engine, "SELECT count(*) FROM user_integrations") == 2
        out = capsys.readouterr().out
        assert f"{RETIRED}: 2 user row(s), tools-only stub: yes" in out
        assert out.endswith("\ndry run: nothing deleted. Re-run with --apply.\n")

    async def test_apply_deletes_the_rows_and_the_stub_and_a_second_run_finds_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await _stub()
        await _link(RETIRED, U1, U2)
        await _link(LIVE_ID, U1)

        await script._run(_args(apply=True))
        first = capsys.readouterr().out
        await script._run(_args(apply=True))

        assert "deleted 2 user row(s), stub deleted: yes" in first
        assert await integration_repository.get_tools(RETIRED) == []
        assert await user_integration_repository.user_ids_with_integration(LIVE_ID) == [U1]
        assert f"{RETIRED}: 0 user row(s), tools-only stub: no" in capsys.readouterr().out

    async def test_apply_reports_when_there_was_no_stub_to_delete(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await _link(RETIRED, U1)

        await script._run(_args(apply=True))

        assert "  deleted 1 user row(s), stub deleted: no\n" in capsys.readouterr().out

    async def test_an_id_with_an_integrations_row_is_refused_and_nothing_is_deleted(
        self, pg_engine: AsyncEngine
    ) -> None:
        await _full_row()
        await _full_row("other-full")
        await _stub("stub-only")
        await _link(RETIRED, U1)

        with pytest.raises(ValueError) as refused:
            await script._run(_args(retired_ids=[RETIRED, "stub-only", "other-full"], apply=True))

        assert str(refused.value) == (
            f"still have an integrations row, not retired: {RETIRED}, other-full"
        )
        assert await integration_repository.get_tools(RETIRED) == TOOLS
        assert await _count(pg_engine, "SELECT count(*) FROM user_integrations") == 1

    async def test_purge_never_deletes_the_tools_of_an_integrations_row(self) -> None:
        await _full_row()

        assert await script.purge(script.RetiredIntegration(RETIRED, [], True)) == (0, False)
        assert await integration_repository.get_tools(RETIRED) == TOOLS

    async def test_every_live_id_is_named_in_the_refusal(self) -> None:
        first, second = OAUTH_INTEGRATIONS[0].id, OAUTH_INTEGRATIONS[1].id

        with pytest.raises(ValueError) as refused:
            await script._run(_args(retired_ids=[first, RETIRED, second]))

        assert str(refused.value) == (
            f"still in OAUTH_INTEGRATIONS, not retired: {first}, {second}"
        )

    async def test_a_toolkit_a_user_added_is_live_and_refused(self) -> None:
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
        await _link("splitwise", U1)

        with pytest.raises(ValueError, match="not retired: splitwise"):
            await script._run(_args(retired_ids=["splitwise"], apply=True))

        assert await user_integration_repository.user_ids_with_integration("splitwise") == [U1]

    async def test_apply_busts_the_per_user_and_global_tool_caches(self, redis: Redis) -> None:
        keys = [
            f"tools:user:{U1}:integration_capabilities",
            f"tool_namespaces:{U1}",
            "mcp:tools:all",
        ]
        for key in keys:
            await redis.set(key, "stale")
        await _stub()
        await _link(RETIRED, U1)

        await script._run(_args(apply=True))

        assert [await redis.exists(key) for key in keys] == [0, 0, 0]


class TestOrphanStubReport:
    async def test_only_stubs_outside_the_catalog_are_reported_with_their_user_counts(
        self,
    ) -> None:
        await _stub(LIVE_ID)
        await _stub()
        await _stub("~retired-last")
        await _link(RETIRED, U1, U2)
        await _link(LIVE_ID, U3)

        orphans = await script.find_orphan_stubs()

        assert orphans == [script.OrphanStub(RETIRED, 2), script.OrphanStub("~retired-last", 0)]

    async def test_the_dry_run_lists_orphans_beyond_the_ids_named(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        await _stub()
        await _stub("gone-too")
        await _link("gone-too", U1)

        await script._run(_args())

        assert await integration_repository.get_tools("gone-too") == TOOLS
        out = capsys.readouterr().out
        assert "tools-only stubs outside OAUTH_INTEGRATIONS: 2" in out
        assert "gone-too: 1 user row(s)" in out
