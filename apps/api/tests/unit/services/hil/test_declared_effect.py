"""A connected app's tool is a read only when its own metadata says so."""

import pytest

from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.models.execute_models import ToolEffect
from app.services.hil.declared_effect import declared_effect
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from tests.factories import make_tool

READ_ONLY_HINT = {MCP_ANNOTATIONS_METADATA_KEY: {"readOnlyHint": True}}


class TestDeclaredEffect:
    def test_an_mcp_read_only_hint_declares_a_read(self) -> None:
        assert declared_effect(make_tool(metadata=READ_ONLY_HINT)) is ToolEffect.READ

    def test_a_read_only_hint_that_is_also_destructive_declares_a_write(self) -> None:
        annotations = {"readOnlyHint": True, "destructiveHint": True}
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("annotations", [{"readOnlyHint": False}, {"readOnlyHint": "true"}])
    def test_a_read_only_hint_that_is_not_true_declares_a_write(
        self, annotations: dict[str, object]
    ) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("annotations", [{}, {"title": "x"}, {"destructiveHint": False}])
    def test_annotations_without_a_read_only_hint_are_silent(
        self, annotations: dict[str, object]
    ) -> None:
        tool = make_tool(metadata={MCP_ANNOTATIONS_METADATA_KEY: annotations})
        assert declared_effect(tool) is None

    def test_a_composio_read_only_tag_declares_a_read(self) -> None:
        tags = ["important", "openWorldHint", "readOnlyHint"]
        assert declared_effect(make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: tags})) is (
            ToolEffect.READ
        )

    @pytest.mark.parametrize("write_tag", ["destructiveHint", "updateHint", "createHint"])
    def test_a_composio_write_tag_beats_a_read_only_tag(self, write_tag: str) -> None:
        tags = ["readOnlyHint", write_tag]
        tool = make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: tags})
        assert declared_effect(tool) is ToolEffect.WRITE

    def test_a_composio_tool_tagged_without_read_only_declares_a_write(self) -> None:
        tool = make_tool(metadata={COMPOSIO_TAGS_METADATA_KEY: ["important", "tasks"]})
        assert declared_effect(tool) is ToolEffect.WRITE

    @pytest.mark.parametrize("metadata", [None, {}, {COMPOSIO_TAGS_METADATA_KEY: "readOnlyHint"}])
    def test_no_metadata_is_silent(self, metadata: dict[str, object] | None) -> None:
        assert declared_effect(make_tool(metadata=metadata)) is None
