"""Unit tests for MCP tool-result parsing and the SSE tool_result payload.

Two guards live here, both of which failed in review:

- _tool_result_to_content replaces mcp_use's str(tool_result.content), which
  leaked pydantic reprs and destroyed images. A str(item) fallback for any
  content type it forgets to handle re-opens exactly that hole.
- _json_safe_tool_result feeds the MCP-UI iframe. Media blocks are plain dicts,
  so they sail through a naive json.dumps serializability probe and ship
  megabytes of base64 into the SSE event.
"""

import base64
import io
import json
from typing import Any

from mcp.types import (
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    TextContent,
    TextResourceContents,
)
from PIL import Image
from pydantic import AnyUrl

from app.agents.llm.multimodal import MessageContent
from app.constants.agents import TOOL_RESULT_NOTE_SEPARATOR
from app.constants.mcp import EMPTY_TOOL_RESULT, MCP_UNSUPPORTED_CONTENT_NOTICE
from app.constants.media import MAX_MEDIA_BLOCKS_PER_TOOL_RESULT
from app.models.workflow_execution_models import parse_result
from app.services.conversation.graph_payloads import _json_safe_tool_result
from app.services.mcp.langchain_adapter import _tool_result_to_content


def _png_b64(color: str = "red") -> str:
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _image(color: str = "red") -> ImageContent:
    return ImageContent(type="image", data=_png_b64(color), mimeType="image/png")


def _text(text: str) -> TextContent:
    return TextContent(type="text", text=text)


def _result(*items: Any) -> CallToolResult:
    return CallToolResult(content=list(items))


class TestToolResultToContent:
    async def test_text_only_result_collapses_to_a_plain_string(self) -> None:
        out = await _tool_result_to_content(_result(_text("line one"), _text("line two")))

        assert out == "line one\nline two"

    async def test_an_embedded_text_resource_yields_its_text_not_a_pydantic_repr(self) -> None:
        """str(item) on an EmbeddedResource gives a repr, not its text — must extract the text."""
        embedded = EmbeddedResource(
            type="resource",
            resource=TextResourceContents(uri=AnyUrl("file:///a.sql"), text="SELECT 1;"),
        )

        out = await _tool_result_to_content(_result(_text("rows: 2"), embedded))

        assert out == "rows: 2\nSELECT 1;"
        assert "TextResourceContents" not in out
        assert "resource=" not in out

    async def test_an_embedded_binary_resource_is_named_not_dumped(self) -> None:
        embedded = EmbeddedResource(
            type="resource",
            resource=BlobResourceContents(uri=AnyUrl("file:///a.bin"), blob="AAAA"),
        )

        out = await _tool_result_to_content(_result(embedded))

        assert out == MCP_UNSUPPORTED_CONTENT_NOTICE.format(kind="EmbeddedResource")

    async def test_an_empty_result_says_so_rather_than_returning_nothing(self) -> None:
        """A void action's empty content must still say so — an empty ToolMessage tells the model nothing."""
        assert await _tool_result_to_content(_result()) == EMPTY_TOOL_RESULT

    async def test_an_image_becomes_a_media_block_carrying_real_pixels(self) -> None:
        out = await _tool_result_to_content(_result(_text("here"), _image()))

        assert isinstance(out, list)
        images = [b for b in out if b["type"] == "image"]
        assert len(images) == 1
        assert Image.open(io.BytesIO(base64.b64decode(images[0]["base64"]))).format == "PNG"

    async def test_a_result_carrying_an_image_stays_a_block_list(self) -> None:
        """Collapsing to a string here would destroy the image entirely."""
        out = await _tool_result_to_content(_result(_image()))

        assert isinstance(out, list)

    async def test_images_beyond_the_budget_are_dropped(self) -> None:
        over = MAX_MEDIA_BLOCKS_PER_TOOL_RESULT + 2
        out = await _tool_result_to_content(_result(*[_image() for _ in range(over)]))
        assert isinstance(out, list)

        assert len([b for b in out if b["type"] == "image"]) == MAX_MEDIA_BLOCKS_PER_TOOL_RESULT

    async def test_the_dropped_notice_is_emitted_once_with_a_count(self) -> None:
        """One notice per dropped image spams the context with identical lines."""
        over = MAX_MEDIA_BLOCKS_PER_TOOL_RESULT + 3
        out = await _tool_result_to_content(_result(*[_image() for _ in range(over)]))
        assert isinstance(out, list)

        notices = [b for b in out if b["type"] == "text"]
        assert len(notices) == 1
        assert "3" in notices[0]["text"]

    async def test_exactly_at_the_budget_nothing_is_dropped(self) -> None:
        at = MAX_MEDIA_BLOCKS_PER_TOOL_RESULT
        out = await _tool_result_to_content(_result(*[_image() for _ in range(at)]))
        assert isinstance(out, list)

        assert len([b for b in out if b["type"] == "image"]) == at
        assert not [b for b in out if b["type"] == "text"]

    async def test_an_undecodable_image_degrades_to_a_note_and_keeps_the_text(self) -> None:
        """A hostile or buggy server must not be able to fail the whole tool call."""
        broken = ImageContent(type="image", data="!!!not base64!!!", mimeType="image/png")

        out = await _tool_result_to_content(_result(_text("still useful"), broken))

        # The image degrades to a text note, so every block is text and the
        # result collapses to a plain string — no image block survives.
        assert isinstance(out, str)
        assert "still useful" in out
        assert "could not be read" in out


class TestStructuredResult:
    async def test_a_structured_result_reads_as_its_document_with_prose_kept_as_a_note(
        self,
    ) -> None:
        """Regression: Manicule's results read as text, so no scout of it could freeze."""
        structured = {"orgId": "org_1", "audits": [{"id": "a1", "title": "Docs audit"}]}
        result = CallToolResult(
            content=[
                _text(json.dumps({"orgId": "org_1", "audits": [{"id": "a1"}]})),
                _text(json.dumps({"conversation_id": "c1"})),
                _text('Input adjusted: orgId (unset) -> "org_1".'),
            ],
            structuredContent=structured,
        )

        out = await _tool_result_to_content(result)

        assert isinstance(out, str)
        assert parse_result(out) == structured
        assert out.endswith(
            f'{TOOL_RESULT_NOTE_SEPARATOR}Input adjusted: orgId (unset) -> "org_1".'
        )

    async def test_several_notes_follow_the_document_one_per_line(self) -> None:
        result = CallToolResult(
            content=[_text("Input adjusted: a."), _text("Input adjusted: b.")],
            structuredContent={"items": []},
        )

        out = await _tool_result_to_content(result)

        assert out == (
            f'{{"items": []}}{TOOL_RESULT_NOTE_SEPARATOR}Input adjusted: a.\nInput adjusted: b.'
        )

    async def test_a_result_with_no_structured_content_reads_as_its_text(self) -> None:
        out = await _tool_result_to_content(_result(_text("Found 1 domain:"), _text("Name: x")))

        assert out == "Found 1 domain:\nName: x"


class TestJsonSafeToolResult:
    def test_a_media_block_list_is_stripped_to_its_text(self) -> None:
        """Media blocks are plain dicts, so json.dumps would embed a megabyte of base64 unstripped."""
        big = "QUJD" * 50_000
        content: MessageContent = [
            {"type": "text", "text": "Image file shot.png"},
            {"type": "image", "base64": big, "mime_type": "image/png"},
        ]

        out = _json_safe_tool_result(content)

        assert out == "Image file shot.png"
        assert big not in str(out)

    def test_a_plain_string_is_returned_unchanged(self) -> None:
        assert _json_safe_tool_result("some tool output") == "some tool output"

    def test_a_text_only_block_list_is_preserved(self) -> None:
        """No media, so nothing to strip — the iframe still gets its structure."""
        content: MessageContent = [{"type": "text", "text": "hi"}]

        assert _json_safe_tool_result(content) == content

    def test_a_non_serializable_block_is_coerced_rather_than_raising(self) -> None:
        class Weird:
            pass

        content: MessageContent = [{"type": "text", "text": "hi", "extra": Weird()}]

        assert _json_safe_tool_result(content) == str(content)
