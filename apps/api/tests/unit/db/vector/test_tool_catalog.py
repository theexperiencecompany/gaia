"""The tool catalog: which documents the seed owns, and what one indexing call hands the store."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from langchain_core.tools import tool
import pytest

from app.agents.tools.core.registry import CategoryOptions, CategoryRisk, ToolRegistry
from app.db.vector import tool_catalog
from app.db.vector.catalog_store import CatalogStore
from app.db.vector.tool_catalog import (
    _builtin_tool_docs,
    cleanup_integration_catalog,
    index_tools_to_store,
    is_dynamic_subagent,
)
from tests.helpers import last_await


def _tool(name: str, description: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, description=description)


@pytest.fixture
def seed(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Record what indexing hands to the seed instead of syncing a database."""
    recorded = AsyncMock()
    monkeypatch.setattr(tool_catalog, "seed_catalog", recorded)
    monkeypatch.setattr(tool_catalog, "get_catalog_store", AsyncMock(return_value=CatalogStore()))
    return recorded


class TestDynamicSubagents:
    def test_a_custom_mcp_pointer_belongs_to_connect_not_the_seed(self) -> None:
        assert is_dynamic_subagent(("subagents", "a1b2c3d4e5f6"))

    def test_a_builtin_pointer_belongs_to_the_seed(self) -> None:
        assert not is_dynamic_subagent(("subagents", "subagent:github"))

    def test_a_tool_is_never_a_pointer(self) -> None:
        assert not is_dynamic_subagent(("gmail", "send_email"))


class TestBuiltinDocs:
    def test_each_tool_is_a_document_in_its_categorys_namespace(self) -> None:
        @tool("send_email", description="Send an email")
        def send_email(body: str) -> str:
            return body

        registry = ToolRegistry()
        registry._add_category(
            name="mail",
            tools=[send_email],
            options=CategoryOptions(space="gmail"),
            risk=CategoryRisk(read_tools=None),
        )

        (doc,) = _builtin_tool_docs(registry)

        assert (doc.namespace, doc.key) == (("gmail",), "send_email")
        assert doc.value == {"description": "Send an email"}
        assert doc.index == ["description"]


class TestIndexToolsToStore:
    async def test_one_namespace_becomes_one_seed_that_removes_the_tools_it_lacks(
        self, seed: AsyncMock
    ) -> None:
        await index_tools_to_store(
            [(_tool("send", "Send mail"), "gmail"), (_tool("draft", "Draft mail"), "gmail")]
        )

        store, docs = last_await(seed).args
        assert isinstance(store, CatalogStore)
        assert [(doc.namespace, doc.key, doc.value) for doc in docs] == [
            (("gmail",), "send", {"description": "Send mail"}),
            (("gmail",), "draft", {"description": "Draft mail"}),
        ]
        assert last_await(seed).kwargs["namespaces"] == ["gmail"]
        assert last_await(seed).kwargs["lock_name"] == "gmail"
        assert last_await(seed).kwargs["keep"] is is_dynamic_subagent

    async def test_two_namespaces_in_one_call_are_refused(self, seed: AsyncMock) -> None:
        with pytest.raises(ValueError, match="one namespace per call"):
            await index_tools_to_store(
                [(_tool("send", "Send mail"), "gmail"), (_tool("post", "Post"), "slack")]
            )

        seed.assert_not_awaited()

    async def test_no_tools_index_nothing(self, seed: AsyncMock) -> None:
        await index_tools_to_store([])

        seed.assert_not_awaited()


class TestCleanup:
    @pytest.mark.parametrize(
        ("server_url", "namespace"),
        [
            ("https://mcp.example.com/v1/", "mcp.example.com/v1"),
            ("not-a-url", "abc123"),
        ],
        ids=["url-derived", "falls-back-to-the-integration-id"],
    )
    async def test_the_pointer_and_the_urls_namespace_are_removed(
        self, monkeypatch: pytest.MonkeyPatch, server_url: str, namespace: str
    ) -> None:
        store = MagicMock()
        store.adelete = AsyncMock()
        store.delete_namespace = AsyncMock(return_value=4)
        monkeypatch.setattr(tool_catalog, "get_catalog_store", AsyncMock(return_value=store))

        await cleanup_integration_catalog("abc123", server_url)

        store.adelete.assert_awaited_once_with(("subagents",), "abc123")
        store.delete_namespace.assert_awaited_once_with(namespace)
