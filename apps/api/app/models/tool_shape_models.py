"""Observed tool output shapes — structure learned from real dispatches.

Scoped per ``ResolvedTool.shape_scope``; one document per (scope, tool_name).
``output_schema`` is a genson-inferred JSON schema of keys and types only — no
value is ever stored. Dicts classified as data-keyed maps contribute their
value shape as ``additionalProperties``, never their keys (see the record-vs-map
classification in ``tool_shape_service``).
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.document_models import StoredDocument


class ToolOutputShapeDocument(StoredDocument):
    tool_name: str
    # "global" for catalog tools; "mcp:<integration_id>" for MCP tools (see
    # ResolvedTool.shape_scope). One record per (scope, tool_name).
    scope: str = "global"
    output_schema: dict[str, Any]
    call_count: int = 0
    last_seen: datetime


class ToolOutputShapeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output_schema: dict[str, Any] | None = None
    call_count: int | None = None
    last_seen: datetime | None = None
