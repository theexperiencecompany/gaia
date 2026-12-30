"""Unit tests for the global MCP tools service (cache + shaping over the repository)."""

from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from app.constants.cache import MCP_TOOLS_CACHE_KEY, MCP_TOOLS_CACHE_TTL
from app.constants.public_pages import PublicPageDomain
from app.models.integration_models import (
    IntegrationToolsRecord,
    McpToolsRollupEntry,
    StoredIntegrationTool,
)
from app.services.mcp import mcp_tools_service
from tests.helpers import last_await

_MOD = "app.services.mcp.mcp_tools_service"


class TestFormatTools:
    def test_strips_and_keeps_named(self):
        result = mcp_tools_service._format_tools(
            [{"name": "  t1  ", "description": "  d1  "}, {"name": "t2", "description": "d2"}]
        )
        assert [t.name for t in result] == ["t1", "t2"]
        assert result[0].description == "d1"

    def test_drops_nameless(self):
        result = mcp_tools_service._format_tools(
            [{"name": "", "description": "x"}, {"name": "  ", "description": "y"}, {"name": "ok"}]
        )
        assert [t.name for t in result] == ["ok"]
        assert result[0].description == ""

    def test_drops_entries_with_a_blank_name(self):
        assert mcp_tools_service._format_tools([{"name": "   ", "description": "blank"}]) == []

    def test_empty_input(self):
        assert mcp_tools_service._format_tools([]) == []


class TestInvalidateMcpToolsCache:
    async def test_drops_the_global_roll_up_key(self):
        with patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del:
            await mcp_tools_service.invalidate_mcp_tools_cache()

        mock_del.assert_awaited_once_with(MCP_TOOLS_CACHE_KEY)


class TestStoreMcpTools:
    async def test_stores_and_busts_cache(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
            patch(f"{_MOD}._schedule_refresh"),
        ):
            mock_repo.get_public = AsyncMock(return_value=None)
            mock_repo.store_tools = AsyncMock()
            await mcp_tools_service.store_mcp_tools("int1", [{"name": "t1", "description": "d"}])

        mock_repo.store_tools.assert_awaited_once()
        integration_id, stored = last_await(mock_repo.store_tools).args
        assert integration_id == "int1"
        assert [t.name for t in stored] == ["t1"]
        mock_del.assert_awaited_once_with(MCP_TOOLS_CACHE_KEY)

    async def test_skips_when_no_valid_tools(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
        ):
            mock_repo.store_tools = AsyncMock()
            await mcp_tools_service.store_mcp_tools("int1", [{"name": "", "description": "d"}])

        mock_repo.store_tools.assert_not_awaited()
        mock_del.assert_not_awaited()

    async def test_skips_when_tool_list_is_empty(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
        ):
            mock_repo.store_tools = AsyncMock()
            await mcp_tools_service.store_mcp_tools("int1", [])

        mock_repo.store_tools.assert_not_awaited()
        mock_del.assert_not_awaited()


class TestStoreMcpToolsBatch:
    async def test_stores_every_integration_with_valid_tools(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
            patch(f"{_MOD}._schedule_refresh"),
        ):
            mock_repo.store_tools_batch = AsyncMock()
            await mcp_tools_service.store_mcp_tools_batch(
                [
                    ("i1", [{"name": "t1", "description": "d1"}]),
                    ("i2", [{"name": "t2", "description": "d2"}]),
                ]
            )

        mock_repo.store_tools_batch.assert_awaited_once()
        (items,) = last_await(mock_repo.store_tools_batch).args
        assert [(iid, [t.name for t in tools]) for iid, tools in items] == [
            ("i1", ["t1"]),
            ("i2", ["t2"]),
        ]
        mock_del.assert_awaited_once()

    async def test_drops_integrations_whose_tools_are_all_invalid(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock),
            patch(f"{_MOD}._schedule_refresh"),
        ):
            mock_repo.store_tools_batch = AsyncMock()
            await mcp_tools_service.store_mcp_tools_batch(
                [("i1", []), ("i2", [{"name": "", "description": "bad"}]), ("i3", [{"name": "t3"}])]
            )

        (items,) = last_await(mock_repo.store_tools_batch).args
        assert [iid for iid, _ in items] == ["i3"]

    async def test_skips_write_when_nothing_valid_remains(self):
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
        ):
            mock_repo.store_tools_batch = AsyncMock()
            await mcp_tools_service.store_mcp_tools_batch(
                [("i1", []), ("i2", [{"name": "", "description": "bad"}])]
            )

        mock_repo.store_tools_batch.assert_not_awaited()
        mock_del.assert_not_awaited()


class TestGetIntegrationTools:
    async def test_dumps_to_dicts(self):
        with patch(f"{_MOD}.integration_repository") as mock_repo:
            mock_repo.get_tools = AsyncMock(
                return_value=[StoredIntegrationTool(name="t1", description="d1")]
            )
            result = await mcp_tools_service.get_integration_tools("int1")

        mock_repo.get_tools.assert_awaited_once_with("int1")
        assert result == [StoredIntegrationTool(name="t1", description="d1")]

    async def test_returns_empty_when_the_repository_fails(self):
        with patch(f"{_MOD}.integration_repository") as mock_repo:
            mock_repo.get_tools = AsyncMock(side_effect=Exception("DB error"))
            assert await mcp_tools_service.get_integration_tools("int1") == []


class TestGetAllMcpTools:
    async def test_returns_cached(self):
        cached = {"int1": McpToolsRollupEntry(tools=[StoredIntegrationTool(name="t1")], name="One")}
        with patch(f"{_MOD}.get_cache", new_callable=AsyncMock, return_value=cached) as mock_get:
            result = await mcp_tools_service.get_all_mcp_tools()
        assert result == cached
        mock_get.assert_awaited_once_with(MCP_TOOLS_CACHE_KEY, dict[str, McpToolsRollupEntry])

    async def test_builds_and_caches_from_repo(self):
        record = IntegrationToolsRecord(
            integration_id="int1",
            name="Integration 1",
            icon_url="https://ex.com/icon.png",
            tools=[StoredIntegrationTool(name="t1", description="d")],
        )
        with (
            patch(f"{_MOD}.get_cache", new_callable=AsyncMock, return_value=None),
            patch(f"{_MOD}.set_cache", new_callable=AsyncMock) as mock_set,
            patch(f"{_MOD}.integration_repository") as mock_repo,
        ):
            mock_repo.all_with_tools = AsyncMock(return_value=[record])
            result = await mcp_tools_service.get_all_mcp_tools()

        assert result["int1"].name == "Integration 1"
        assert result["int1"].icon_url == "https://ex.com/icon.png"
        assert result["int1"].tools == [StoredIntegrationTool(name="t1", description="d")]
        mock_set.assert_awaited_once_with(
            MCP_TOOLS_CACHE_KEY,
            {"int1": result["int1"]},
            ttl=MCP_TOOLS_CACHE_TTL,
            model=dict[str, McpToolsRollupEntry],
        )

    async def test_returns_empty_when_the_repository_fails(self):
        with (
            patch(f"{_MOD}.get_cache", new_callable=AsyncMock, return_value=None),
            patch(f"{_MOD}.set_cache", new_callable=AsyncMock) as mock_set,
            patch(f"{_MOD}.integration_repository") as mock_repo,
        ):
            mock_repo.all_with_tools = AsyncMock(side_effect=Exception("DB error"))
            result = await mcp_tools_service.get_all_mcp_tools()

        assert result == {}
        mock_set.assert_not_awaited()


class TestStoreMcpToolsClearsThePublicPages:
    """A published integration's marketplace page lists its tools."""

    @pytest.mark.parametrize(
        ("published", "changed", "expected"),
        [
            pytest.param(True, True, [PublicPageDomain.INTEGRATIONS], id="published, changed"),
            pytest.param(True, False, [], id="published, unchanged"),
            pytest.param(False, True, [], id="not published"),
        ],
    )
    async def test_only_a_published_integration_whose_tools_changed_clears_them_and_is_reviewed(
        self, published: bool, changed: bool, expected: list[PublicPageDomain]
    ) -> None:
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock),
            patch(f"{_MOD}._schedule_refresh"),
            patch(f"{_MOD}.invalidate_public_pages", new_callable=AsyncMock) as invalidate_pages,
            patch(f"{_MOD}.queue_published_review", new_callable=AsyncMock) as review,
        ):
            mock_repo.get_public = AsyncMock(return_value=MagicMock() if published else None)
            mock_repo.store_tools = AsyncMock(return_value=changed)
            await mcp_tools_service.store_mcp_tools("int-1", [{"name": "new"}])

        assert all(call.args == ("int-1",) for call in mock_repo.get_public.await_args_list)
        assert [c.args[0] for c in invalidate_pages.await_args_list] == expected
        # Its tools can turn after the publish that vouched for them.
        assert review.await_args_list == [call("int-1")] * len(expected)


class TestAnUnchangedListKeepsTheRollUp:
    """Every connect reports its tools; dropping the shared roll-up each time rebuilt it 100 times a day."""

    async def test_one_integration(self) -> None:
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
            patch(f"{_MOD}._schedule_refresh") as refresh,
        ):
            mock_repo.store_tools = AsyncMock(return_value=False)
            await mcp_tools_service.store_mcp_tools("int-1", [{"name": "same"}])

        mock_del.assert_not_awaited()
        refresh.assert_not_called()

    async def test_a_batch(self) -> None:
        with (
            patch(f"{_MOD}.integration_repository") as mock_repo,
            patch(f"{_MOD}.delete_cache", new_callable=AsyncMock) as mock_del,
            patch(f"{_MOD}._schedule_refresh") as refresh,
        ):
            mock_repo.store_tools_batch = AsyncMock(return_value=False)
            await mcp_tools_service.store_mcp_tools_batch([("int-1", [{"name": "same"}])])

        mock_del.assert_not_awaited()
        refresh.assert_not_called()
