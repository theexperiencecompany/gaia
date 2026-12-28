"""What a connected app's tool declares about itself: whether it only reads."""

from langchain_core.tools import BaseTool

from app.constants.hil import (
    COMPOSIO_TAGS_METADATA_KEY,
    COMPOSIO_WRITE_TAGS,
    MCP_DESTRUCTIVE_HINT,
    MCP_READ_ONLY_HINT,
)
from app.models.execute_models import ToolEffect
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY


def declared_effect(tool: BaseTool) -> ToolEffect | None:
    """Return what the tool's own metadata says it does; None when it says nothing.

    MCP: a true destructiveHint is WRITE, else a present readOnlyHint decides (only true
    reads). Composio: a tags list declares, READ when tagged readOnlyHint with no write tag.
    """
    metadata = tool.metadata
    if metadata is None:
        return None
    annotations = metadata.get(MCP_ANNOTATIONS_METADATA_KEY)
    if isinstance(annotations, dict):
        if annotations.get(MCP_DESTRUCTIVE_HINT) is True:
            return ToolEffect.WRITE
        if MCP_READ_ONLY_HINT in annotations:
            return _effect_when(annotations[MCP_READ_ONLY_HINT] is True)
    tags = metadata.get(COMPOSIO_TAGS_METADATA_KEY)
    if isinstance(tags, list | tuple | frozenset | set):
        return _effect_when(
            MCP_READ_ONLY_HINT in tags and not COMPOSIO_WRITE_TAGS.intersection(tags)
        )
    return None


def _effect_when(reads: bool) -> ToolEffect:
    return ToolEffect.READ if reads else ToolEffect.WRITE
