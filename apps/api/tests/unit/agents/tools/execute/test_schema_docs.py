"""render_tool_doc — the doc discovery and get_tool_schema share: compact, budgeted, never invented."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field, JsonValue
import pytest

from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.tools.execute.schema_docs import render_tool_doc
from app.agents.tools.execute.tool_info import tool_contract
from app.constants.execute import ARGS_SCHEMA_MAX_CHARS, RETURNS_INLINE_MAX_CHARS
from app.db.repositories.tool_shapes import tool_shapes_repository
from app.models.tool_shape_models import ToolOutputShapeDocument


class _Args(BaseModel):
    query: str = Field(description="Search query")
    max_results: int = 25


ARGS_HEADER = "Args for execute(tool_name=..., data={...}), ? = optional:"
UNDOCUMENTED = "Return shape: undocumented; inspect first response."


def _tool(
    args_schema: type[BaseModel] | dict[str, Any] | None = _Args,
    output: dict[str, JsonValue] | None = None,
    name: str = "GMAIL_FETCH_EMAILS",
    description: str = "Fetch emails.",
) -> StructuredTool:
    tool = StructuredTool.from_function(
        # Without a declared schema the tool's own signature is its schema: here, no args.
        func=lambda: None,
        name=name,
        description=description,
        metadata={"output_parameters": output} if output else None,
    )
    if args_schema is not None:
        tool.args_schema = args_schema
    return tool


async def _doc(
    tool: StructuredTool,
    budget: int = RETURNS_INLINE_MAX_CHARS,
    observed: ToolOutputShapeDocument | None = None,
) -> str:
    with patch.object(tool_shapes_repository, "get_shape", new=AsyncMock(return_value=observed)):
        info = await tool_contract(ResolvedTool(tool.name, tool, True))
    return render_tool_doc(info, budget)


def _observed(schema: dict[str, JsonValue], calls: int) -> ToolOutputShapeDocument:
    return ToolOutputShapeDocument(
        tool_name="GMAIL_FETCH_EMAILS",
        output_schema=schema,
        call_count=calls,
        last_seen=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _wide_output(fields: int) -> dict[str, JsonValue]:
    return {
        "type": "object",
        "properties": {
            "data": {
                "type": "object",
                "properties": {
                    f"field_{i}": {"type": "object", "properties": {"leaf": {"type": "string"}}}
                    for i in range(fields)
                },
            }
        },
    }


@pytest.mark.unit
class TestRenderToolDoc:
    async def test_a_documented_tool_reads_header_args_returns_then_usage(self) -> None:
        output: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"messages": {"type": "array", "items": {"type": "string"}}},
            "required": ["messages"],
        }
        assert (await _doc(_tool(output=output))).split("\n") == [
            "## GMAIL_FETCH_EMAILS",
            "Fetch emails.",
            ARGS_HEADER,
            "query: str  # Search query",
            "max_results?: int  # [default: 25]",
            "Returns: {messages:str[]}",
        ]

    async def test_without_a_returns_budget_the_doc_carries_args_only(self) -> None:
        output: dict[str, JsonValue] = {"type": "object", "properties": {"id": {"type": "string"}}}
        with patch.object(tool_shapes_repository, "get_shape", new=AsyncMock(return_value=None)):
            info = await tool_contract(
                ResolvedTool("GMAIL_FETCH_EMAILS", _tool(output=output), True)
            )
        assert render_tool_doc(info, None).split("\n") == [
            "## GMAIL_FETCH_EMAILS",
            "Fetch emails.",
            ARGS_HEADER,
            "query: str  # Search query",
            "max_results?: int  # [default: 25]",
        ]

    async def test_a_tool_with_no_description_schema_or_shape_still_documents_its_call(
        self,
    ) -> None:
        assert (await _doc(_tool(args_schema=None, description=""))).split("\n") == [
            "## GMAIL_FETCH_EMAILS",
            ARGS_HEADER,
            "obj",
            UNDOCUMENTED,
        ]

    async def test_an_observed_shape_renders_with_its_confidence(self) -> None:
        observed = _observed({"type": "object", "properties": {"ok": {"type": "boolean"}}}, 17)
        doc = await _doc(_tool(), observed=observed)
        assert doc.endswith("Returns: {ok?:bool}\n(shape observed from real calls)")

    async def test_the_provider_shape_wins_and_needs_no_confidence_note(self) -> None:
        observed = _observed({"type": "object", "properties": {"ok": {"type": "boolean"}}}, 17)
        output: dict[str, JsonValue] = {"type": "object", "properties": {"id": {"type": "string"}}}
        doc = await _doc(_tool(output=output), observed=observed)
        assert doc.endswith("Returns: {id?:str}")
        assert "observed from" not in doc

    async def test_a_return_shape_over_budget_collapses_by_depth(self) -> None:
        doc = await _doc(_tool(output=_wide_output(25)))
        returns = doc.split("Returns: ")[1].split("\n")
        assert len(returns[0]) <= RETURNS_INLINE_MAX_CHARS
        assert "field_0?:obj" in returns[0]
        assert returns[1] == "(deeper fields omitted for size; the real data has them)"
        assert len(returns) == 2

    async def test_a_larger_budget_keeps_more_of_the_shape(self) -> None:
        doc = await _doc(_tool(output=_wide_output(50)), budget=4000)
        assert "field_0?:{leaf?:str}" in doc

    async def test_internal_params_never_reach_the_doc(self) -> None:
        class _WithInternal(BaseModel):
            query: str

        schema = _WithInternal.model_json_schema()
        schema["properties"]["__runnable_config__"] = {"type": "string"}
        assert "__runnable_config__" not in await _doc(_tool(args_schema=schema))

    async def test_huge_args_schema_never_starves_the_rest_of_the_doc(self) -> None:
        # Real case: GOOGLECALENDAR_EVENTS_LIST's args schema alone exceeded the
        # doc cap, clipping away Returns and the usage line mid-JSON.
        deep_args = {
            "type": "object",
            "properties": {
                f"arg_{i}": {
                    "type": "object",
                    "properties": {"nested": {"type": "string", "description": "z" * 200}},
                }
                for i in range(60)
            },
        }
        doc = await _doc(_tool(args_schema=deep_args))
        assert doc.endswith(UNDOCUMENTED)
        assert "arg_0?: obj\n" in doc  # descriptions and deep nesting went, top-level fields stayed
        assert "(nested fields omitted for size)" in doc
        assert "z" * 10 not in doc

    async def test_every_section_is_budgeted(self) -> None:
        huge: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                f"field_{i}": {"type": "string", "description": "x" * 80} for i in range(400)
            },
        }
        doc = await _doc(_tool(args_schema=huge, output=huge, description="d" * 5000))
        fixed_lines = len(ARGS_HEADER) + len("## GMAIL_FETCH_EMAILS") + 200
        assert len(doc) <= 240 + ARGS_SCHEMA_MAX_CHARS + RETURNS_INLINE_MAX_CHARS + fixed_lines

    async def test_a_malformed_required_still_renders_the_doc(self) -> None:
        schema = {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": [{"not": "a name"}, "q"],
        }
        doc = await _doc(_tool(args_schema=schema))
        assert "\nq: str\n" in doc

    async def test_a_schema_carrying_a_python_value_still_renders(self) -> None:
        """Python-built dict schemas can carry non-JSON defaults; a doc must render them, not crash retrieval."""
        schema = {
            "type": "object",
            "properties": {"at": {"type": "string", "default": datetime(2026, 1, 1, tzinfo=UTC)}},
        }
        doc = await _doc(_tool(args_schema=schema))
        assert 'at?: str  # [default: "2026-01-01T00:00:00Z"]' in doc


def _calendar_like_args() -> dict[str, JsonValue]:
    """Shaped like GOOGLECALENDAR_CREATE_EVENT: verbose descriptions and examples push the JSON past budget."""
    properties: dict[str, JsonValue] = {
        f"option_{i}": {
            "type": "boolean",
            "description": "An option that changes how the event is created. " * 3,
            "examples": [True, False],
        }
        for i in range(20)
    }
    properties["start_datetime"] = {
        "type": "string",
        "format": "date-time",
        "description": "Event start in ISO 8601.",
        "examples": ["2026-01-01T10:00:00"],
    }
    properties["visibility"] = {
        "type": "string",
        "enum": ["default", "public", "private"],
        "default": "default",
    }
    return {"type": "object", "properties": properties, "required": ["start_datetime"]}


class _Attachment(BaseModel):
    url: str = Field(description="A fetchable URL to the file.")


class _SendArgs(BaseModel):
    subject: str
    attachments: list[_Attachment] | None = None


@pytest.mark.unit
class TestOversizedArgsKeepTheirContract:
    async def test_types_required_and_constraints_survive_a_schema_over_budget(self) -> None:
        """Regression: an over-budget args schema collapsed to bare field names, dropping every type, required marker and constraint."""
        doc = await _doc(_tool(args_schema=_calendar_like_args()))
        assert "start_datetime: str" in doc
        assert "format: date-time" in doc
        assert 'visibility?: "default"|"public"|"private"' in doc
        assert "option_0?: bool" in doc
        assert '"fields":' not in doc

    async def test_a_nested_model_renders_its_fields_not_a_ref(self) -> None:
        """Regression: a $ref'd nested model (GMAIL_SEND_EMAIL attachments) reached the model as a $defs pointer to chase."""
        doc = await _doc(_tool(args_schema=_SendArgs))
        assert "attachments?: {\n  url: str  # A fetchable URL to the file.\n}[]" in doc
        assert "$ref" not in doc

    async def test_compact_header_omits_repeated_args_preamble(self) -> None:
        with patch.object(tool_shapes_repository, "get_shape", new=AsyncMock(return_value=None)):
            info = await tool_contract(ResolvedTool("GMAIL_FETCH_EMAILS", _tool(), True))
        doc = render_tool_doc(info, None, compact_header=True)
        assert ARGS_HEADER not in doc
        assert "query: str  # Search query" in doc

    @pytest.mark.regression
    async def test_important_workflow_directive_survives_summary_clipping(self) -> None:
        """Regression: clipping long tool descriptions dropped GMAIL_SEND_EMAIL's appended IMPORTANT WORKFLOW guidance."""
        verbose_provider_preamble = (
            "Sends an email using Gmail API using the authenticated user's Google account with full "
            "support for recipients, subject lines, and rich body content. "
            + (
                "Supports multipart MIME payloads, custom headers, thread alignment, inline attachments, "
                "and RFC 2822 formatting across primary and alias sender addresses. " * 4
            )
        )
        desc = (
            f"{verbose_provider_preamble}\n\n"
            "IMPORTANT WORKFLOW: Unless the user explicitly requests immediate sending, prefer "
            "creating a draft first using GMAIL_CREATE_EMAIL_DRAFT for user review. If a draft "
            "was already created in the current conversation, use GMAIL_SEND_DRAFT with the "
            "draft_id instead of this tool."
        )
        doc = await _doc(_tool(name="GMAIL_SEND_EMAIL", description=desc))
        assert "IMPORTANT WORKFLOW:" in doc
        assert "GMAIL_CREATE_EMAIL_DRAFT" in doc
        assert "GMAIL_SEND_DRAFT" in doc
        assert "RFC 2822 formatting" not in doc

    async def test_record_array_return_schema_appends_compact_record_fields_line(self) -> None:
        output: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                "data": {
                    "type": "object",
                    "properties": {
                        "pull_requests": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "number": {"type": "integer"},
                                    "title": {"type": "string"},
                                    "state": {"type": "string"},
                                    "author": {"type": "string"},
                                },
                            },
                        }
                    },
                }
            },
        }
        doc = await _doc(_tool(name="GITHUB_LIST_PULL_REQUESTS", output=output))
        assert "Record fields: number, title, state, author" in doc

    async def test_wide_record_array_caps_record_fields_line_at_120_chars(self) -> None:
        props: dict[str, JsonValue] = {
            f"very_long_field_name_{i}": {"type": "string"} for i in range(25)
        }
        observed = _observed(
            {
                "type": "object",
                "properties": {
                    "items": {"type": "array", "items": {"type": "object", "properties": props}}
                },
            },
            5,
        )
        doc = await _doc(_tool(), observed=observed)
        field_lines = [ln for ln in doc.splitlines() if ln.startswith("Record fields: ")]
        assert len(field_lines) == 1
        assert len(field_lines[0]) <= 120
        assert field_lines[0].endswith(", ...")
        assert doc.endswith("(shape observed from real calls)")
