"""MCP proxy schemas."""

from app.schemas.mcp.requests import (
    McpOAuthRedirect,
    MCPProxyPromptsListRequest,
    MCPProxyResourceReadRequest,
    MCPProxyResourcesListRequest,
    MCPProxyResourceTemplatesListRequest,
    MCPProxyToolCallRequest,
)
from app.schemas.mcp.responses import (
    MCPConnectionTestResponse,
    MCPProxyPromptsListResponse,
    MCPProxyResourceReadResponse,
    MCPProxyResourcesListResponse,
    MCPProxyResourceTemplatesListResponse,
    MCPProxyToolCallResponse,
)

__all__ = [
    "McpOAuthRedirect",
    "MCPConnectionTestResponse",
    "MCPProxyToolCallRequest",
    "MCPProxyResourcesListRequest",
    "MCPProxyResourceTemplatesListRequest",
    "MCPProxyResourceReadRequest",
    "MCPProxyPromptsListRequest",
    "MCPProxyToolCallResponse",
    "MCPProxyResourcesListResponse",
    "MCPProxyResourceTemplatesListResponse",
    "MCPProxyResourceReadResponse",
    "MCPProxyPromptsListResponse",
]
