"""Resilient LangChain adapter that skips tools with invalid schemas.

This adapter wraps the standard SanitizingLangChainAdapter and adds
resilience by catching schema conversion errors on a per-tool basis,
allowing valid tools to work even if some tools have malformed schemas.

It also memoizes mcp_use's jsonschema_to_pydantic at module import time —
a fresh cold connect for a server with 339 tools used to spend ~2.5s rebuilding
Pydantic classes that are deterministic functions of the schema content. The
cache lives per worker, so the first cold connect still pays the cost; every
subsequent cold connect (post worker restart, post LRU eviction) skips it.
"""

from functools import lru_cache
import json
from typing import Annotated, cast, override

from langchain_core.tools import BaseTool
from mcp.types import Tool
import mcp_use.agents.adapters.langchain_adapter as _mcp_use_lc_adapter
from mcp_use.client.client import MCPClient
from mcp_use.client.connectors.base import BaseConnector
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.constants.log_tags import LogTag
from app.services.mcp.langchain_adapter import SanitizingLangChainAdapter
from app.utils.schema_fixes import patch_tool_schema
from shared.py.wide_events import log

_ORIGINAL_JSONSCHEMA_TO_PYDANTIC = _mcp_use_lc_adapter.jsonschema_to_pydantic


@lru_cache(maxsize=10000)
def _cached_jsonschema_to_pydantic_by_key(schema_key: str) -> type[BaseModel]:
    # mcp_use's jsonschema_to_pydantic is untyped (returns Any); it always
    # builds a pydantic model class from a JSON schema.
    return _ORIGINAL_JSONSCHEMA_TO_PYDANTIC(json.loads(schema_key))


def _memoized_jsonschema_to_pydantic(schema: dict[str, object]) -> type[BaseModel]:
    """Drop-in replacement for mcp_use's jsonschema_to_pydantic with an LRU cache.

    Falls through to the original when the schema isn't JSON-serializable. Do
    not pass default=str to json.dumps — it would build a lossy cache key and
    risk two different schemas mapping to the same Pydantic model.
    """
    try:
        key = json.dumps(schema, sort_keys=True)
    except (TypeError, ValueError):
        return _ORIGINAL_JSONSCHEMA_TO_PYDANTIC(schema)
    return _cached_jsonschema_to_pydantic_by_key(key)


_mcp_use_lc_adapter.jsonschema_to_pydantic = _memoized_jsonschema_to_pydantic  # ty: ignore[invalid-assignment]  # the patch replaces it on purpose


def _a_string_or_none(value: object) -> object:
    return value if isinstance(value, str) else None


# A resource URI that is not a string names no resource.
_ResourceUri = Annotated[str | None, BeforeValidator(_a_string_or_none)]


class _McpUi(BaseModel):
    """The ui block of an MCP tool's _meta; csp and permissions are forwarded to the client as sent."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    resource_uri: _ResourceUri = Field(default=None, alias="resourceUri")
    csp: object = None
    permissions: object = Field(default_factory=list)


class _McpToolMeta(BaseModel):
    """An MCP tool's _meta, as far as the UI resource goes; ui/resourceUri is the legacy flat key."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    ui: _McpUi = Field(default_factory=_McpUi)
    flat_resource_uri: _ResourceUri = Field(default=None, alias="ui/resourceUri")

    @field_validator("ui", mode="before")
    @classmethod
    def _a_non_object_ui_is_empty(cls, value: object) -> object:
        return value if isinstance(value, dict) else {}

    def mcp_ui(self) -> dict[str, object] | None:
        """Return the mcp_ui metadata a tool card renders, or None when no resource is named."""
        resource_uri = self.ui.resource_uri or self.flat_resource_uri
        if not resource_uri:
            return None
        return {
            "resource_uri": resource_uri,
            "csp": self.ui.csp,
            "permissions": self.ui.permissions,
        }


def _mcp_ui(tool: Tool) -> dict[str, object] | None:
    if tool.meta is None:
        return None
    return _McpToolMeta.model_validate(tool.meta).mcp_ui()


def _normalized(tool: Tool, integration_id: str) -> Tool:
    try:
        return patch_tool_schema(tool)
    except Exception as e:
        log.warning(
            f"{LogTag.MCP} Could not normalize schema for",
            integration_id=integration_id,
            name=tool.name,
            error=str(e),
            error_type=type(e).__name__,
        )
        return tool


async def _list_tools(connector: BaseConnector, integration_id: str) -> list[Tool]:
    try:
        mcp_tools = cast("list[Tool]", await connector.list_tools())
    except Exception as e:
        log.error(
            f"{LogTag.MCP} Failed to list tools",
            integration_id=integration_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        raise
    log.info(
        f"{LogTag.MCP} MCP server returned tools",
        integration_id=integration_id,
        mcp_tools_count=len(mcp_tools),
    )
    return mcp_tools


class ResilientLangChainAdapter(SanitizingLangChainAdapter):
    """LangChain adapter that skips the tools whose schemas fail to convert, keeping the rest."""

    @override
    async def create_tools(self, client: MCPClient) -> list[BaseTool]:
        """Create LangChain tools, skipping any with invalid schemas."""
        sessions = client.get_all_active_sessions()
        if not sessions:
            log.warning(f"{LogTag.MCP} No active sessions found in client")
            return []
        # One session per integration client.
        integration_id, session = next(iter(sessions.items()))
        log.set_ns("mcp", integration_id=integration_id)
        mcp_tools = await _list_tools(session.connector, integration_id)
        if not mcp_tools:
            log.warning(
                f"{LogTag.MCP} No tools returned from MCP server", integration_id=integration_id
            )
            return []

        converted: list[BaseTool] = []
        failed: list[tuple[str, str]] = []
        for tool in mcp_tools:
            try:
                langchain_tool = self._converted(
                    _normalized(tool, integration_id), session.connector
                )
            except Exception as e:
                failed.append((tool.name, str(e)))
                log.warning(
                    f"{LogTag.MCP} Failed to convert tool",
                    integration_id=integration_id,
                    tool_name=tool.name,
                    error_type=type(e).__name__,
                )
                continue
            if langchain_tool is not None:
                converted.append(langchain_tool)

        if failed:
            log.warning(
                f"{LogTag.MCP} [{integration_id}] Skipped {len(failed)} tools with invalid schemas:\n"
                + "\n".join(f"  - {name}: {error}" for name, error in failed)
            )
        if not converted:
            error_summary = "\n".join(f"  - {name}: {error}" for name, error in failed[:5])
            raise ValueError(
                f"Failed to convert any tools from {integration_id}. "
                f"All {len(mcp_tools)} tools have invalid schemas:\n{error_summary}"
            )
        log.info(
            f"{LogTag.MCP} Successfully converted / tools",
            integration_id=integration_id,
            successfully_converted_count=len(converted),
            mcp_tools_count=len(mcp_tools),
        )
        return converted

    def _converted(self, tool: Tool, connector: BaseConnector) -> BaseTool | None:
        """Convert tool, stamping its mcp_ui metadata; None for a tool the adapter disallows."""
        langchain_tool = self._convert_tool(tool, connector)
        if langchain_tool is None:
            return None
        mcp_ui = _mcp_ui(tool)
        if mcp_ui is not None:
            if langchain_tool.metadata is None:
                langchain_tool.metadata = {}
            langchain_tool.metadata["mcp_ui"] = mcp_ui
        return langchain_tool
