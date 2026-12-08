"""Unit tests for app.agents.llm.image_codec (ImageCodec / InlineImage).

The codec is the single gate every inline image passes through, so its job is to
make a provider request safe: real image, honest MIME, bounded bytes and pixels.
These tests attack exactly that — the declared MIME is assumed hostile, and the
decode is assumed to fail late.
"""

import base64
import io
import struct
from typing import Any
import zlib

from PIL import Image
import pytest

from app.agents.llm.image_codec import ImageCodec, InlineImage, InvalidImageError
from app.constants.media import (
    DOWNSCALE_LONGEST_EDGE,
    JPEG_MIME,
    MAX_IMAGE_FILE_BYTES,
    MAX_IMAGE_PIXELS,
    PNG_MIME,
    TARGET_INLINE_IMAGE_BYTES,
    WEBP_MIME,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _encode(fmt: str, size: tuple[int, int] = (32, 32), color: str = "red", **kwargs: Any) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def _sniff(inline: InlineImage) -> str | None:
    """Return the format Pillow reads back from the block's actual payload."""
    return Image.open(io.BytesIO(base64.b64decode(inline.base64))).format


# ---------------------------------------------------------------------------
# The declared MIME is never trusted — the bytes are.
# ---------------------------------------------------------------------------


class TestMimeIsSniffedNotDeclared:
    async def test_png_bytes_are_labelled_png_regardless_of_file_extension(self) -> None:
        """Regression: PNG saved as photo.jpg was labelled image/jpeg, which 400s the whole turn on Gemini."""
        assert ImageCodec.mime_for_path("/workspace/photo.jpg") == JPEG_MIME

        inline = await ImageCodec.from_bytes(_encode("PNG"))

        assert inline.mime_type == PNG_MIME
        assert _sniff(inline) == "PNG"

    async def test_declared_mime_cannot_smuggle_a_gif_past_the_provider_safe_set(self) -> None:
        """A GIF declared as image/png must still transcode — GIF isn't in PROVIDER_SAFE_IMAGE_MIMES."""
        inline = await ImageCodec.from_base64(base64.b64encode(_encode("GIF")).decode())

        assert inline.mime_type == JPEG_MIME
        assert _sniff(inline) == "JPEG"

    async def test_the_emitted_mime_always_matches_the_emitted_bytes(self) -> None:
        """The block's mime_type and its payload can never disagree."""
        by_mime = {PNG_MIME: "PNG", JPEG_MIME: "JPEG", WEBP_MIME: "WEBP"}
        for fmt in ("PNG", "JPEG", "WEBP", "GIF", "BMP"):
            inline = await ImageCodec.from_bytes(_encode(fmt))
            assert by_mime[inline.mime_type] == _sniff(inline), f"{fmt} produced a mismatched block"

    async def test_provider_safe_formats_pass_through_without_a_needless_transcode(self) -> None:
        """A small in-spec PNG must keep its own bytes — not be re-encoded to JPEG."""
        data = _encode("PNG")
        inline = await ImageCodec.from_bytes(data)

        assert inline.mime_type == PNG_MIME
        assert base64.b64decode(inline.base64) == data

    async def test_a_format_with_no_safe_mime_transcodes_rather_than_emitting_none(self) -> None:
        """BMP decodes but has no provider-safe MIME — it must not ship as-is."""
        inline = await ImageCodec.from_bytes(_encode("BMP"))

        assert inline.mime_type == JPEG_MIME
        assert _sniff(inline) == "JPEG"


# ---------------------------------------------------------------------------
# Late decode failures must arrive as InvalidImageError, not a raw OSError.
# ---------------------------------------------------------------------------


class TestDecodeFailuresAreTyped:
    async def test_truncated_image_on_the_transcode_path_raises_invalid_image(self) -> None:
        """The full decode in _transcode (hit by every GIF and oversized image) must raise InvalidImageError, not a raw OSError."""
        full = _encode("JPEG", size=(3000, 3000), quality=95)  # oversized -> transcodes
        truncated = full[: len(full) // 2]

        with pytest.raises(InvalidImageError, match="could not be re-encoded"):
            await ImageCodec.from_bytes(truncated)

    async def test_non_image_bytes_raise_invalid_image(self) -> None:
        with pytest.raises(InvalidImageError, match="not a decodable image"):
            await ImageCodec.from_bytes(b"this is not an image, it is prose")

    async def test_empty_bytes_raise_invalid_image(self) -> None:
        with pytest.raises(InvalidImageError):
            await ImageCodec.from_bytes(b"")

    async def test_malformed_base64_raises_invalid_image(self) -> None:
        with pytest.raises(InvalidImageError, match="not valid base64"):
            await ImageCodec.from_base64("!!! not base64 !!!")

    def test_invalid_image_is_catchable_as_value_error(self) -> None:
        """Callers that catch ValueError (read_tool's size guard) must still work."""
        assert issubclass(InvalidImageError, ValueError)


# ---------------------------------------------------------------------------
# Budgets: bytes and pixels are independent, and either alone forces a transcode.
# ---------------------------------------------------------------------------


class TestBudgets:
    async def test_oversized_pixels_are_downscaled_even_when_bytes_are_tiny(self) -> None:
        """Providers bill by pixel area, so a tiny-byte 4000x4000 PNG must still be downscaled."""
        data = _encode("PNG", size=(4000, 4000), color="white")
        assert len(data) <= TARGET_INLINE_IMAGE_BYTES, "fixture must be small in bytes"

        inline = await ImageCodec.from_bytes(data)

        width, height = Image.open(io.BytesIO(base64.b64decode(inline.base64))).size
        assert max(width, height) <= DOWNSCALE_LONGEST_EDGE

    async def test_an_image_exactly_at_the_edge_limit_is_not_downscaled(self) -> None:
        """Boundary: <= not <. Exactly-at-the-limit must pass through."""
        data = _encode("PNG", size=(DOWNSCALE_LONGEST_EDGE, 100), color="white")
        inline = await ImageCodec.from_bytes(data)

        width, _ = Image.open(io.BytesIO(base64.b64decode(inline.base64))).size
        assert width == DOWNSCALE_LONGEST_EDGE
        assert inline.mime_type == PNG_MIME, "in-spec image should not have been transcoded"

    async def test_one_pixel_over_the_edge_limit_is_downscaled(self) -> None:
        data = _encode("PNG", size=(DOWNSCALE_LONGEST_EDGE + 1, 100), color="white")
        inline = await ImageCodec.from_bytes(data)

        width, _ = Image.open(io.BytesIO(base64.b64decode(inline.base64))).size
        assert width <= DOWNSCALE_LONGEST_EDGE
        assert inline.mime_type == JPEG_MIME

    async def test_bytes_over_the_hard_limit_are_refused_before_decoding(self) -> None:
        with pytest.raises(InvalidImageError, match="exceeds"):
            await ImageCodec.from_bytes(b"\x89PNG" + b"\x00" * MAX_IMAGE_FILE_BYTES)

    async def test_oversized_base64_is_refused_without_materializing_the_payload(self) -> None:
        """Checks encoded length first, so a hostile MCP server can't force allocating a 200 MB decode."""
        huge_b64 = "A" * (int(MAX_IMAGE_FILE_BYTES * 4 / 3) + 8)

        with pytest.raises(InvalidImageError, match="exceeds"):
            await ImageCodec.from_base64(huge_b64)

    async def test_oversized_bytes_transcode_even_when_the_dimensions_are_in_spec(self) -> None:
        """Bytes and pixels are independent budgets — a ~2.5MB in-spec-dimension PNG must still be re-encoded."""
        buf = io.BytesIO()
        Image.effect_noise((1000, 1000), 64).convert("RGB").save(buf, format="PNG")
        data = buf.getvalue()
        assert len(data) > TARGET_INLINE_IMAGE_BYTES, "fixture must bust the byte budget"

        inline = await ImageCodec.from_bytes(data)

        assert inline.mime_type == JPEG_MIME
        assert len(inline.data) <= TARGET_INLINE_IMAGE_BYTES
        assert inline.data == base64.b64decode(inline.base64)


# ---------------------------------------------------------------------------
# Extension gate + block shape
# ---------------------------------------------------------------------------


class TestMimeForPathAndBlock:
    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/workspace/a.png", PNG_MIME),
            ("/workspace/a.PNG", PNG_MIME),
            ("/workspace/a.jpeg", JPEG_MIME),
            ("/workspace/dir.png/notes.txt", None),
            ("/workspace/archive.tar.gz", None),
            ("/workspace/noext", None),
            # A file literally named ".png" is a dotfile with no extension, so it
            # is not treated as an image — matches PurePosixPath(".png").suffix.
            ("/workspace/.png", None),
        ],
    )
    def test_mime_for_path(self, path: str, expected: str | None) -> None:
        assert ImageCodec.mime_for_path(path) == expected

    async def test_to_block_emits_the_canonical_v1_data_content_block(self) -> None:
        """The block shape is a provider contract: langchain_openrouter and Gemini both key off type/base64."""
        inline = await ImageCodec.from_bytes(_encode("PNG"))
        block = inline.to_block()

        assert block["type"] == "image"
        assert block["mime_type"] == PNG_MIME
        assert block["base64"] == inline.base64
        assert Image.open(io.BytesIO(base64.b64decode(block["base64"]))).format == "PNG"


def _blank_png(width: int, height: int) -> bytes:
    """Build a 1-bit width x height PNG by hand: tiny on disk, its header all probe reads."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    rows = (b"\x00" * (1 + (width + 7) // 8)) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


class TestProbe:
    def test_an_image_at_the_pixel_budget_passes(self) -> None:
        width, height = 5_000, MAX_IMAGE_PIXELS // 5_000
        assert width * height == MAX_IMAGE_PIXELS
        assert ImageCodec.probe(_blank_png(width, height)) == ("image/png", (width, height))

    def test_one_row_past_the_budget_is_refused_naming_its_size(self) -> None:
        width, height = 4_000, MAX_IMAGE_PIXELS // 4_000 + 1
        with pytest.raises(InvalidImageError) as refused:
            ImageCodec.probe(_blank_png(width, height))
        assert str(refused.value) == (
            f"image is {width}x{height} ({width * height} pixels); "
            f"exceeds the {MAX_IMAGE_PIXELS}-pixel limit"
        )
