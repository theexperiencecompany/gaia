"""
Upload validation — size / filename / MIME / magic-byte checks.

Prevents oversize uploads from exhausting memory, blocks double-extension
polyglots (e.g. shell.php.png), and rejects files whose client-claimed
Content-Type does not match the actual bytes.
"""

from __future__ import annotations

import io
import zipfile

from fastapi import HTTPException, UploadFile, status

from app.constants.files import (
    FLAC_MIME,
    M4A_MIME,
    MP3_MIME,
    OGG_MIME,
    WAV_MIME,
    X_M4A_MIME,
    ZIP_MIME,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_ZIP_ENTRIES = 200
MAX_ZIP_UNCOMPRESSED_BYTES = 50 * 1024 * 1024

# Allowed (content-type, magic-bytes-prefix) pairs.
# Each entry: (content_type, cloudinary resource_type, list of byte signatures)
_ALLOWED_TYPES: dict[str, tuple[str, tuple[bytes, ...]]] = {
    "image/png": ("image", (b"\x89PNG\r\n\x1a\n",)),
    "image/jpeg": ("image", (b"\xff\xd8\xff",)),
    "image/gif": ("image", (b"GIF87a", b"GIF89a")),
    "image/webp": ("image", (b"RIFF",)),
    "image/bmp": ("image", (b"BM",)),
    "application/pdf": ("raw", (b"%PDF-",)),
    "text/plain": ("raw", ()),
    "text/markdown": ("raw", ()),
    "text/csv": ("raw", ()),
    "text/rtf": ("raw", (b"{\\rtf",)),
    "application/json": ("raw", ()),
    "application/epub+zip": ("raw", (b"PK\x03\x04",)),
    "application/vnd.oasis.opendocument.text": ("raw", (b"PK\x03\x04",)),
    "application/vnd.oasis.opendocument.spreadsheet": ("raw", (b"PK\x03\x04",)),
    "application/vnd.oasis.opendocument.presentation": ("raw", (b"PK\x03\x04",)),
    "application/msword": ("raw", (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",)),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (
        "raw",
        (b"PK\x03\x04",),
    ),
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": (
        "raw",
        (b"PK\x03\x04",),
    ),
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": (
        "raw",
        (b"PK\x03\x04",),
    ),
    MP3_MIME: ("raw", (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa")),
    WAV_MIME: ("raw", (b"RIFF",)),
    M4A_MIME: ("raw", ()),
    X_M4A_MIME: ("raw", ()),
    OGG_MIME: ("raw", (b"OggS",)),
    FLAC_MIME: ("raw", (b"fLaC",)),
    ZIP_MIME: ("raw", (b"PK\x03\x04", b"PK\x05\x06")),
}

# The accepted content types, derived from the allowlist above so a caller that
# needs to know what an upload may claim (the GAIA-Bench harness picks a content
# type per attachment extension) cannot drift from what this module enforces.
ALLOWED_CONTENT_TYPES: frozenset[str] = frozenset(_ALLOWED_TYPES)

# Extensions that must never appear in an uploaded filename, even as a
# secondary extension. Blocks the `.php.png` polyglot trick.
_DANGEROUS_EXTENSIONS = frozenset(
    {
        "php",
        "php3",
        "php4",
        "php5",
        "phtml",
        "exe",
        "dll",
        "so",
        "dylib",
        "bat",
        "cmd",
        "sh",
        "ps1",
        "jsp",
        "asp",
        "aspx",
        "cgi",
        "pl",
        "py",
        "rb",
        "jar",
        "war",
        "ear",
        "msi",
        "app",
        "deb",
        "rpm",
        "html",
        "htm",
        "xhtml",
        "svg",  # HTML-ish served from CDN = stored XSS
        "js",
        "mjs",
    }
)


def _filename_extensions(filename: str) -> list[str]:
    """Return every extension in the filename, lowercased (foo.tar.gz -> ['tar','gz'])."""
    base = filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    parts = base.split(".")
    return [p.lower() for p in parts[1:]] if len(parts) > 1 else []


def validate_filename(filename: str | None) -> None:
    """Raise 400 if filename is missing, contains path separators, or has a dangerous extension anywhere."""
    if not filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename is required.",
        )
    if "/" in filename or "\\" in filename or "\x00" in filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename must not contain path separators.",
        )
    exts = _filename_extensions(filename)
    for ext in exts:
        if ext in _DANGEROUS_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Filename contains a disallowed extension (.{ext}).",
            )


def validate_content_type(
    content_type: str | None,
) -> tuple[str, str, tuple[bytes, ...]]:
    """Ensure the client-supplied content-type is in the allowlist.

    Returns (normalized_content_type, cloudinary_resource_type, magic_signatures).
    """
    if not content_type:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Content type is required.",
        )
    normalized = content_type.split(";")[0].strip().lower()
    if normalized not in _ALLOWED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported content type: {normalized}.",
        )
    resource_type, signatures = _ALLOWED_TYPES[normalized]
    return normalized, resource_type, signatures


def enforce_size_preflight(content_length: int | None) -> None:
    """Reject oversize uploads before reading any bytes, based on Content-Length header."""
    if content_length is not None and content_length > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
        )


async def read_bounded(file: UploadFile) -> bytes:
    """Read the upload body into memory with a hard cap.

    Reads one byte past the limit so oversize bodies are detected even when
    Content-Length was absent or lied.
    """
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File size exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
        )
    return content


def verify_magic_bytes(content: bytes, signatures: tuple[bytes, ...]) -> None:
    """Confirm the payload actually starts with one of the allowed signatures."""
    if not signatures:
        return  # text/json/csv etc. have no reliable magic; skip
    if not any(content.startswith(sig) for sig in signatures):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not match the claimed content type.",
        )


def verify_webp_container(content: bytes) -> None:
    """Confirm RIFF payloads are actually WebP containers."""
    if len(content) < 12 or not content.startswith(b"RIFF") or content[8:12] != b"WEBP":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not match the claimed content type.",
        )


def verify_wav_container(content: bytes) -> None:
    """Confirm RIFF payloads are actually WAVE audio containers."""
    if len(content) < 12 or not content.startswith(b"RIFF") or content[8:12] != b"WAVE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not match the claimed content type.",
        )


def verify_mp4_container(content: bytes) -> None:
    """Confirm MP4/M4A payloads carry an ISO Base Media ftyp box header at bytes 4:8."""
    if len(content) < 8 or content[4:8] != b"ftyp":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not match the claimed content type.",
        )


def verify_safe_zip(content: bytes) -> None:
    """Confirm a ZIP payload is well-formed, bounded against zip bombs, and free of unsafe entries."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content is not a valid ZIP archive.",
        ) from exc

    if len(entries) > MAX_ZIP_ENTRIES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"ZIP archive exceeds the {MAX_ZIP_ENTRIES}-entry limit.",
        )

    total_uncompressed = 0
    for info in entries:
        member = info.filename
        raw_has_null = False
        offset = info.header_offset
        if offset + 30 <= len(content) and content[offset : offset + 4] == b"PK\x03\x04":
            raw_name_len = int.from_bytes(content[offset + 26 : offset + 28], "little")
            raw_has_null = b"\x00" in content[offset + 30 : offset + 30 + raw_name_len]
        if "\x00" in member or raw_has_null:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ZIP archive contains an entry with a null byte in its path.",
            )
        if member.startswith(("/", "\\")) or (len(member) >= 2 and member[1] == ":"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ZIP archive contains an entry with an absolute path.",
            )
        if ".." in member.replace("\\", "/").split("/"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ZIP archive contains a path traversal entry.",
            )
        for ext in _filename_extensions(member):
            if ext in _DANGEROUS_EXTENSIONS:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"ZIP archive contains a disallowed entry extension (.{ext}).",
                )
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"ZIP archive uncompressed size exceeds the "
                    f"{MAX_ZIP_UNCOMPRESSED_BYTES // (1024 * 1024)} MB limit."
                ),
            )


async def validate_upload(file: UploadFile, content_length: int | None) -> tuple[bytes, str, str]:
    """
    Full upload validation pipeline. Raises HTTPException on any failure.

    Returns (content_bytes, normalized_content_type, cloudinary_resource_type).
    """
    enforce_size_preflight(content_length)
    validate_filename(file.filename)
    normalized, resource_type, signatures = validate_content_type(file.content_type)
    content = await read_bounded(file)
    verify_magic_bytes(content, signatures)
    if normalized == "image/webp":
        verify_webp_container(content)
    elif normalized == WAV_MIME:
        verify_wav_container(content)
    elif normalized in (M4A_MIME, X_M4A_MIME):
        verify_mp4_container(content)
    elif normalized == ZIP_MIME:
        verify_safe_zip(content)
    return content, normalized, resource_type
