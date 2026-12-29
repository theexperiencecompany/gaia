"""Unit tests for upload validation helpers."""

import io
from unittest.mock import AsyncMock, MagicMock
import zipfile

from fastapi import HTTPException
import pytest

from app.constants.files import (
    FLAC_MIME,
    M4A_MIME,
    MP3_MIME,
    OGG_MIME,
    WAV_MIME,
    X_M4A_MIME,
    ZIP_MIME,
)
from app.utils.upload_validation import (
    MAX_ZIP_ENTRIES,
    validate_upload,
    verify_mp4_container,
    verify_safe_zip,
    verify_wav_container,
    verify_webp_container,
)


class TestVerifyWebpContainer:
    def test_valid_webp_container_passes(self) -> None:
        verify_webp_container(b"RIFF\x10\x00\x00\x00WEBPVP8 ")

    @pytest.mark.parametrize(
        "content",
        [
            b"RIFF\x10\x00\x00\x00AVI ",
            b"XXXX\x10\x00\x00\x00WEBPVP8 ",
            b"RIFF",
            b"",
        ],
    )
    def test_invalid_webp_container_raises_400(self, content: bytes) -> None:
        with pytest.raises(HTTPException) as exc_info:
            verify_webp_container(content)

        assert exc_info.value.status_code == 400
        assert "does not match" in exc_info.value.detail


class TestValidateUploadWebp:
    pytestmark = pytest.mark.asyncio

    async def test_valid_webp_upload_passes(self) -> None:
        file = MagicMock()
        file.filename = "image.webp"
        file.content_type = "image/webp"
        file.read = AsyncMock(return_value=b"RIFF\x10\x00\x00\x00WEBPVP8 ")

        content, content_type, resource_type = await validate_upload(file, content_length=None)

        assert content == b"RIFF\x10\x00\x00\x00WEBPVP8 "
        assert content_type == "image/webp"
        assert resource_type == "image"

    async def test_rejects_riff_file_claimed_as_webp(self) -> None:
        file = MagicMock()
        file.filename = "video.webp"
        file.content_type = "image/webp"
        file.read = AsyncMock(return_value=b"RIFF\x10\x00\x00\x00AVI LIST")

        with pytest.raises(HTTPException) as exc_info:
            await validate_upload(file, content_length=None)

        assert exc_info.value.status_code == 400
        assert "does not match" in exc_info.value.detail


class TestValidateUploadExtraFormats:
    """The anydoc-extracted formats (RTF/EPUB/ODF/DOC) pass with real magic bytes; a mislabeled payload is rejected."""

    pytestmark = pytest.mark.asyncio

    @pytest.mark.parametrize(
        ("filename", "content_type", "payload"),
        [
            ("note.rtf", "text/rtf", b"{\\rtf1\\ansi Hello"),
            ("book.epub", "application/epub+zip", b"PK\x03\x04book"),
            ("doc.odt", "application/vnd.oasis.opendocument.text", b"PK\x03\x04odt"),
            ("sheet.ods", "application/vnd.oasis.opendocument.spreadsheet", b"PK\x03\x04ods"),
            ("deck.odp", "application/vnd.oasis.opendocument.presentation", b"PK\x03\x04odp"),
            ("legacy.doc", "application/msword", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest"),
        ],
    )
    async def test_extra_formats_pass_validation(
        self, filename: str, content_type: str, payload: bytes
    ) -> None:
        file = MagicMock()
        file.filename = filename
        file.content_type = content_type
        file.read = AsyncMock(return_value=payload)

        content, normalized, resource_type = await validate_upload(file, content_length=None)

        assert content == payload
        assert normalized == content_type
        assert resource_type == "raw"

    async def test_svg_filename_still_rejected(self) -> None:
        """image/svg+xml is not in the allowlist and .svg filenames stay blocked."""
        file = MagicMock()
        file.filename = "icon.svg"
        file.content_type = "image/svg+xml"
        file.read = AsyncMock(return_value=b"<svg></svg>")

        with pytest.raises(HTTPException) as exc_info:
            await validate_upload(file, content_length=None)

        assert exc_info.value.status_code == 400
        assert "disallowed extension" in exc_info.value.detail


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in entries.items():
            archive.writestr(name, body)
    return buf.getvalue()


class TestValidateUploadAudio:
    pytestmark = pytest.mark.asyncio

    @pytest.mark.parametrize(
        ("filename", "content_type", "payload"),
        [
            ("clip.mp3", MP3_MIME, b"ID3\x03\x00\x00\x00\x00\x00\x00"),
            ("frame_fb.mp3", MP3_MIME, b"\xff\xfb\x50\xc4\x00\x00"),
            ("frame_f3.mp3", MP3_MIME, b"\xff\xf3\x50\xc4\x00\x00"),
            ("frame_f2.mp3", MP3_MIME, b"\xff\xf2\x50\xc4\x00\x00"),
            ("frame_fa.mp3", MP3_MIME, b"\xff\xfa\x50\xc4\x00\x00"),
            ("sound.wav", WAV_MIME, b"RIFF\x24\x00\x00\x00WAVEfmt "),
            ("note.m4a", M4A_MIME, b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00"),
            ("note.m4a", X_M4A_MIME, b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00"),
            ("voice.ogg", OGG_MIME, b"OggS\x00\x02\x00\x00"),
            ("lossless.flac", FLAC_MIME, b"fLaC\x00\x00\x00\x22"),
        ],
    )
    async def test_valid_audio_uploads_pass(
        self, filename: str, content_type: str, payload: bytes
    ) -> None:
        file = MagicMock()
        file.filename = filename
        file.content_type = content_type
        file.read = AsyncMock(return_value=payload)

        content, normalized, resource_type = await validate_upload(file, content_length=None)

        assert content == payload
        assert normalized == content_type
        assert resource_type == "raw"

    @pytest.mark.parametrize(
        ("filename", "content_type", "payload"),
        [
            ("fake.mp3", MP3_MIME, b"not an mp3 payload"),
            ("fake.wav", WAV_MIME, b"RIFF\x10\x00\x00\x00AVI LIST"),
            ("short.wav", WAV_MIME, b"RIFF\x00\x00"),
            ("fake.m4a", M4A_MIME, b"\x00\x00\x00\x20NOTFaaaa"),
            ("short.m4a", X_M4A_MIME, b"\x00\x00ft"),
            ("fake.ogg", OGG_MIME, b"NOTOGG"),
            ("fake.flac", FLAC_MIME, b"NOTFLAC"),
        ],
    )
    async def test_mislabeled_audio_payload_rejected_with_400(
        self, filename: str, content_type: str, payload: bytes
    ) -> None:
        file = MagicMock()
        file.filename = filename
        file.content_type = content_type
        file.read = AsyncMock(return_value=payload)

        with pytest.raises(HTTPException) as exc_info:
            await validate_upload(file, content_length=None)

        assert exc_info.value.status_code == 400
        assert "does not match" in exc_info.value.detail

    def test_verify_wav_and_mp4_container_helpers(self) -> None:
        verify_wav_container(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        verify_mp4_container(b"\x00\x00\x00\x18ftypM4A ")


class TestValidateUploadSafeZip:
    pytestmark = pytest.mark.asyncio

    async def test_valid_zip_with_office_and_data_files_passes(self) -> None:
        payload = _make_zip(
            {
                "food_duplicates.xls": b"xls-bytes",
                "nested/CATEGORIES.xml": b"<cats><cat>A</cat></cats>",
                "Job Listing.pdf": b"%PDF-1.4",
                "Applicants.xlsx": b"xlsx-bytes",
                "notes.txt": b"hello",
                "data.csv": b"a,b\n1,2\n",
                "meta.json": b'{"ok":true}',
                "chart.png": b"\x89PNG\r\n\x1a\n",
            }
        )
        file = MagicMock()
        file.filename = "bundle.zip"
        file.content_type = ZIP_MIME
        file.read = AsyncMock(return_value=payload)

        content, normalized, resource_type = await validate_upload(file, content_length=None)

        assert content == payload
        assert normalized == ZIP_MIME
        assert resource_type == "raw"

    async def test_empty_zip_archive_passes(self) -> None:
        payload = _make_zip({})
        file = MagicMock()
        file.filename = "empty.zip"
        file.content_type = ZIP_MIME
        file.read = AsyncMock(return_value=payload)

        content, normalized, resource_type = await validate_upload(file, content_length=None)

        assert content == payload
        assert normalized == ZIP_MIME
        assert resource_type == "raw"

    async def test_corrupt_zip_with_pk_prefix_rejected(self) -> None:
        file = MagicMock()
        file.filename = "corrupt.zip"
        file.content_type = ZIP_MIME
        file.read = AsyncMock(return_value=b"PK\x03\x04not-a-valid-zip")

        with pytest.raises(HTTPException) as exc_info:
            await validate_upload(file, content_length=None)

        assert exc_info.value.status_code == 400
        assert "valid ZIP" in exc_info.value.detail

    def test_rejects_zip_with_too_many_entries(self) -> None:
        payload = _make_zip({f"f_{i}.txt": b"x" for i in range(MAX_ZIP_ENTRIES + 1)})

        with pytest.raises(HTTPException) as exc_info:
            verify_safe_zip(payload)

        assert exc_info.value.status_code == 400
        assert "entry limit" in exc_info.value.detail

    def test_rejects_zip_bomb_exceeding_uncompressed_limit(self) -> None:
        payload = _make_zip({"bomb.txt": b"\x00" * (51 * 1024 * 1024)})

        with pytest.raises(HTTPException) as exc_info:
            verify_safe_zip(payload)

        assert exc_info.value.status_code == 400
        assert "50 MB limit" in exc_info.value.detail

    @pytest.mark.parametrize(
        "bad_member",
        [
            "/etc/passwd",
            "\\windows\\system.ini",
            "C:\\evil.txt",
            "../escape.txt",
            "dir/../../escape.txt",
            "dir\\..\\..\\escape.txt",
            "script.sh",
            "nested/payload.exe",
            "polyglot.php.png",
        ],
    )
    def test_rejects_unsafe_zip_member(self, bad_member: str) -> None:
        payload = _make_zip({bad_member: b"data"})

        with pytest.raises(HTTPException) as exc_info:
            verify_safe_zip(payload)

        assert exc_info.value.status_code == 400

    def test_rejects_zip_member_with_raw_null_byte(self) -> None:
        # Python's ZipInfo truncates filenames at NUL when writing, so craft the raw header bytes.
        payload = _make_zip({"nullXbyte.txt": b"data"}).replace(
            b"nullXbyte.txt", b"null\x00byte.txt"
        )

        with pytest.raises(HTTPException) as exc_info:
            verify_safe_zip(payload)

        assert exc_info.value.status_code == 400
        assert "null byte" in exc_info.value.detail
