"""Activating an app describes all its tools; only the ones a run uses are built, and few stay so.

Notion's 50 tools held 56 MB from the first use of any one of them until the next restart.
"""

from collections.abc import Iterator
import copy
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from composio import before_execute as service_before_execute
from langchain_core.tools import ToolException
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel
import pytest

from app.constants.integrations import BUILT_COMPOSIO_TOOLS_MAX
from app.services.composio import langchain_composio_service as service
from app.services.composio.composio_service import ComposioService
from app.services.composio.langchain_composio_service import LangchainProvider, StructuredTool
from tests.factories import make_composio_tool

INPUT = {
    "type": "object",
    "title": "CreatePage",
    "properties": {"title": {"type": "string", "description": "The page's title"}},
    "required": ["title"],
}


@pytest.fixture
def models_built(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    service._built.cache_clear()
    spy = MagicMock(side_effect=service.json_schema_to_model)
    monkeypatch.setattr(service, "json_schema_to_model", spy)
    yield spy
    service._built.cache_clear()


def _tools(
    count: int, calls: list[tuple[str, dict[str, Any]]] | None = None
) -> list[StructuredTool]:
    def execute(slug: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if calls is not None:
            calls.append((slug, arguments["title"]))
        return {"successful": True, "data": {}, "error": None}

    described = [
        make_composio_tool(slug=f"NOTION_{number}").model_copy(
            update={"input_parameters": copy.deepcopy(INPUT), "description": " Make a page.\n"}
        )
        for number in range(count)
    ]
    return LangchainProvider().wrap_tools(described, execute)


@pytest.mark.unit
class TestToolsAreBuiltOnUse:
    def test_describing_an_app_builds_none_of_its_tools(self, models_built: MagicMock) -> None:
        tools = _tools(5)

        assert [tool.name for tool in tools] == [f"NOTION_{n}" for n in range(5)]
        assert {tool.description for tool in tools} == {"Make a page."}
        models_built.assert_not_called()

    def test_using_a_tool_builds_that_one_once(self, models_built: MagicMock) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []
        tools = _tools(5, calls)

        for title in ("a", "b"):
            assert tools[3].invoke({"title": title})["successful"] is True

        assert calls == [("NOTION_3", "a"), ("NOTION_3", "b")]
        models_built.assert_called_once()

    def test_the_model_is_shown_the_same_arguments(self, models_built: MagicMock) -> None:
        (tool,) = _tools(1)

        assert isinstance(tool.args_schema, type)
        assert issubclass(tool.args_schema, BaseModel)
        shown = convert_to_openai_tool(tool)["function"]
        assert shown["name"] == "NOTION_0"
        assert shown["parameters"]["required"] == ["title"]
        assert shown["parameters"]["properties"]["title"]["description"] == "The page's title"

    def test_invalid_arguments_are_still_handed_back(self, models_built: MagicMock) -> None:
        (tool,) = _tools(1)

        assert tool.invoke({})["successful"] is False

    def test_a_call_is_recorded_against_the_tools_app(self, models_built: MagicMock) -> None:
        (tool,) = _tools(1)

        with patch.object(service, "log") as log:
            tool.invoke({"title": "a"})

        assert log.set.call_args.kwargs["composio_tool_invocation"]["toolkit"] == "gmail"

    def test_a_tools_own_error_is_handed_back_as_text(self, models_built: MagicMock) -> None:
        def execute(slug: str, arguments: dict[str, Any]) -> dict[str, Any]:
            raise ToolException("the page is locked")

        described = make_composio_tool().model_copy(
            update={"input_parameters": copy.deepcopy(INPUT)}
        )

        tool = LangchainProvider().wrap_tool(described, execute)

        assert tool.invoke({"title": "a"}) == "the page is locked"

    def test_only_so_many_stay_built(self, models_built: MagicMock) -> None:
        tools = _tools(BUILT_COMPOSIO_TOOLS_MAX + 1)

        for tool in tools:
            assert tool.args_schema is not None

        assert service._built.cache_info().currsize == BUILT_COMPOSIO_TOOLS_MAX
        assert tools[0].invoke({"title": "built again"})["successful"] is True
        assert models_built.call_count == len(tools) + 1

    def test_a_missing_attribute_is_still_missing(self) -> None:
        (tool,) = _tools(1)

        with pytest.raises(AttributeError, match="no_such_thing"):
            _ = tool.no_such_thing


@pytest.mark.unit
class TestTheSdkKeepsNoSchemas:
    """The SDK records every tool it ever fetched, whole: 112 MB once each app had been used."""

    def _service(self) -> tuple[ComposioService, MagicMock]:
        composio = ComposioService("test-key")
        client = MagicMock()
        described = make_composio_tool("NOTION_CREATE").model_copy(
            update={"input_parameters": copy.deepcopy(INPUT)}
        )
        client.tools.list.side_effect = lambda **_: MagicMock(
            items=[described.model_copy(deep=True)]
        )
        client.tools.retrieve.return_value = described
        client.tools.execute.return_value.model_dump.return_value = {"successful": True}
        composio.composio.tools._client = client
        return composio, client

    def test_a_fetched_tool_is_recorded_without_its_schemas_and_still_runs(
        self, models_built: MagicMock
    ) -> None:
        composio, client = self._service()

        (tool,) = composio.composio.tools.get(user_id="user-1", toolkits=["notion"])

        recorded = composio.composio.tools._tool_schemas["NOTION_CREATE"]
        assert (recorded.input_parameters, recorded.output_parameters) == ({}, {})
        assert recorded.toolkit.slug == "gmail"
        assert set(tool.args) == {"title"}
        assert tool.invoke({"title": "Plan"}) == {"successful": True}
        assert client.tools.execute.call_args.kwargs["arguments"]["title"] == "Plan"

    def test_a_tool_first_seen_by_its_call_is_recorded_without_its_schemas(self) -> None:
        composio, _ = self._service()

        composio.composio.tools.execute(
            "NOTION_CREATE", {"title": "Plan"}, dangerously_skip_version_check=True
        )

        assert composio.composio.tools._tool_schemas["NOTION_CREATE"].input_parameters == {}

    async def test_the_hooks_cover_every_tool_of_the_app(self) -> None:
        composio, _ = self._service()
        module = "app.services.composio.composio_service"
        composio._store_tool_metadata = AsyncMock()

        with (
            patch(f"{module}.custom_tools_registry") as custom,
            patch(f"{module}.before_execute", side_effect=service_before_execute) as before,
        ):
            custom.get_tool_names.return_value = []
            tools = await composio.get_tools("notion")

        assert [tool.name for tool in tools] == ["NOTION_CREATE"]
        assert before.call_args.kwargs["tools"] == ["NOTION_CREATE"]
