"""Observed tool output shapes — structure learned from real dispatches.

Shared for a catalog tool, kept per MCP integration for an MCP tool (ResolvedTool.mcp_integration_id);
one document per (integration_id, tool_name).
``output_schema`` is a genson-inferred JSON schema of keys and types only — no
value is ever stored. Dicts classified as data-keyed maps contribute their
value shape as ``additionalProperties``, never their keys (see the record-vs-map
classification in ``tool_shape_service``).
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.document_models import StoredDocument
from app.models.field_types import Int32, NonBlankStr


class ToolOutputShapeDocument(StoredDocument):
    tool_name: NonBlankStr
    integration_id: str | None = None
    output_schema: dict[str, Any]
    call_count: Int32 = 0
    last_seen: datetime


class ToolOutputShapeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output_schema: dict[str, Any] | None = None
    call_count: Int32 | None = None
    last_seen: datetime | None = None
