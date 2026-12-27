"""wrap_tool carries the tool's Composio tags and the provider's output schema into tool.metadata."""

import json
from typing import Any

import pytest

from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.tools.execute.schema_docs import render_tool_doc
from app.agents.tools.execute.tool_info import tool_contract
from app.constants.execute import OUTPUT_SCHEMA_JSON_METADATA_KEY, RETURNS_INLINE_MAX_CHARS
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.services.composio.langchain_composio_service import LangchainProvider
from tests.factories import make_composio_tool

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "data": {"type": "object", "properties": {"messages": {"type": "array"}}},
        "successful": {"type": "boolean"},
        "error": {"type": "string"},
    },
}


def _noop_execute(slug: str, arguments: dict[str, Any]) -> dict[str, Any]:
    del slug, arguments
    return {"successful": True, "data": {}, "error": None}


@pytest.mark.unit
class TestWrapToolMetadata:
    def test_the_tools_composio_tags_land_on_tool_metadata_beside_the_output_schema(self) -> None:
        wrapped = LangchainProvider().wrap_tool(
            make_composio_tool(output_parameters=OUTPUT_SCHEMA, tags=["readOnlyHint"]),
            _noop_execute,
        )
        assert wrapped.metadata == {
            COMPOSIO_TAGS_METADATA_KEY: ["readOnlyHint"],
            OUTPUT_SCHEMA_JSON_METADATA_KEY: json.dumps(OUTPUT_SCHEMA),
        }

    def test_a_shapeless_output_schema_sets_no_output_parameters(self) -> None:
        # The factory default has empty properties — a Returns section saying
        # "an object" documents nothing and must not render.
        wrapped = LangchainProvider().wrap_tool(
            make_composio_tool(slug="GMAIL_STAR_EMAIL"), _noop_execute
        )
        assert wrapped.metadata == {COMPOSIO_TAGS_METADATA_KEY: []}

    @pytest.mark.usefixtures("no_observed_tool_shapes")
    async def test_the_discovery_doc_carries_the_returns(self) -> None:
        wrapped = LangchainProvider().wrap_tool(
            make_composio_tool(output_parameters=OUTPUT_SCHEMA), _noop_execute
        )
        info = await tool_contract(ResolvedTool(wrapped.name, wrapped, True))
        doc = render_tool_doc(info, RETURNS_INLINE_MAX_CHARS)
        assert "Returns: {data?:{messages?:any[]}, successful?:bool, error?:str}" in doc
