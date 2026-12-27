"""Publish a shared file as an immutable snapshot, and sign the tokens that load it.

A snapshot is the file's bytes as they were when the link was minted (or the
agent rewrote the file), stored under a random content_id that is also its
origin on the content domain. The type it is served as comes from the bytes,
not the name: a declared type the magic bytes disagree with is a download.
"""

import asyncio
import base64
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import hmac
import io
import re
import secrets
from typing import cast
from urllib.parse import urlsplit

import filetype
from PIL import Image, ImageOps
import pymupdf

from app.agents.llm.image_codec import ImageCodec
from app.config.settings import settings
from app.constants.files import BlobKind
from app.constants.short_links import (
    CONTENT_HMAC_DOMAIN,
    CONTENT_ID_ALPHABET,
    CONTENT_ID_LENGTH,
    CONTENT_TOKEN_TTL_SECONDS,
    DOWNLOAD_MIME,
    EXECUTABLE_EXTENSIONS,
    MAX_HTML_SNAPSHOT_BYTES,
    MAX_PUBLISHED_BYTES_PER_DAY,
    MAX_SNAPSHOT_BYTES,
    MAX_STORED_SNAPSHOT_BYTES,
    MAX_SVG_SNAPSHOT_BYTES,
    PUBLISHED_BYTES_KEY,
    PUBLISHED_BYTES_TTL_SECONDS,
    REPEAT_ABUSE_TAKEDOWNS,
    THUMBNAIL_MAX_BYTES,
    THUMBNAIL_PATH,
    THUMBNAIL_SIZE,
)
from app.db.redis import redis_cache
from app.db.repositories.short_links import short_link_repository
from app.models.short_link_models import (
    ContentRestriction,
    LinkAccess,
    LinkContent,
    LinkSnapshot,
    PublishRejection,
    RenderMode,
    ShortLink,
    ShortLinkTargetType,
)
from app.services.analytics_service import analytics_day_start, capture
from app.services.blob_store import link_content_store
from app.services.links.access import servable_content
from app.services.links.spec import SnapshotSource
from shared.py.analytics import UserId
from shared.py.analytics.catalog.short_links import (
    ShortLinkContentPublished,
    ShortLinkContentRestricted,
    ShortLinkPublishRejected,
    ShortLinkSizeBucket,
)
from shared.py.wide_events import log

VIDEO_WEBM = "video/webm"
AUDIO_OGG = "audio/ogg"
AUDIO_WAV = "audio/wav"
AUDIO_X_WAV = "audio/x-wav"


# Declared types served as themselves once the bytes agree; anything else is TEXT or a download.
_RENDER_BY_MIME: dict[str, RenderMode] = {
    "text/html": RenderMode.FRAME_ACTIVE,
    "application/xhtml+xml": RenderMode.FRAME_ACTIVE,
    "image/png": RenderMode.IMAGE,
    "image/jpeg": RenderMode.IMAGE,
    "image/gif": RenderMode.IMAGE,
    "image/webp": RenderMode.IMAGE,
    "image/avif": RenderMode.IMAGE,
    "image/svg+xml": RenderMode.IMAGE_SVG,
    "application/pdf": RenderMode.PDF,
    "video/mp4": RenderMode.MEDIA,
    VIDEO_WEBM: RenderMode.MEDIA,
    "audio/mpeg": RenderMode.MEDIA,
    AUDIO_OGG: RenderMode.MEDIA,
    AUDIO_WAV: RenderMode.MEDIA,
    AUDIO_X_WAV: RenderMode.MEDIA,
}
# Declared types outside text/* that are still text, so they are served as TEXT.
_TEXT_APPLICATION_TYPES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/yaml",
        "application/x-yaml",
        "application/javascript",
        "application/x-sh",
    }
)
# Types whose bytes are text: they must decode as UTF-8 and carry no binary signature.
_TEXTUAL_RENDERS = frozenset({RenderMode.FRAME_ACTIVE, RenderMode.IMAGE_SVG, RenderMode.TEXT})
# What filetype reports for a matching binary: webm and wav sniff under another name.
_MAGIC_ALIASES: dict[str, frozenset[str]] = {
    VIDEO_WEBM: frozenset({VIDEO_WEBM, "video/x-matroska"}),
    AUDIO_WAV: frozenset({AUDIO_X_WAV, AUDIO_WAV}),
    AUDIO_X_WAV: frozenset({AUDIO_X_WAV, AUDIO_WAV}),
    AUDIO_OGG: frozenset({AUDIO_OGG, "video/ogg"}),
}
_SIZE_CAPS: dict[RenderMode, int] = {
    RenderMode.FRAME_ACTIVE: MAX_HTML_SNAPSHOT_BYTES,
    RenderMode.IMAGE_SVG: MAX_SVG_SNAPSHOT_BYTES,
}
# A hint that narrows the obvious credential forms, not a phishing guard: an obfuscated or
# script-built form passes it. The content origin's isolation and reports are the guard.
_LOOKS_LIKE_CREDENTIAL_FORM = re.compile(
    rb"""<input\b[^>]*\btype\s*=\s*["']?password|autocomplete\s*=\s*["']?cc-""", re.IGNORECASE
)
_SIZE_BUCKETS: tuple[tuple[int, ShortLinkSizeBucket], ...] = (
    (100 * 1024, "lt_100kb"),
    (1024 * 1024, "lt_1mb"),
    (10 * 1024 * 1024, "lt_10mb"),
)


@dataclass(frozen=True, slots=True)
class ServedType:
    mime: str
    render: RenderMode


def new_content_id() -> str:
    return "".join(secrets.choice(CONTENT_ID_ALPHABET) for _ in range(CONTENT_ID_LENGTH))


def _is_text(data: bytes) -> bool:
    if filetype.guess_mime(data) is not None:
        return False
    try:
        data.decode()
    except UnicodeDecodeError:
        return False
    return True


def served_type(declared_mime: str, data: bytes) -> ServedType:
    """Decide what the bytes are served as: the declared type when the bytes agree, else a download."""
    render = _RENDER_BY_MIME.get(declared_mime)
    if render is None and (
        declared_mime.startswith("text/") or declared_mime in _TEXT_APPLICATION_TYPES
    ):
        render = RenderMode.TEXT
    if render is None:
        return ServedType(DOWNLOAD_MIME, RenderMode.DOWNLOAD)
    if render in _TEXTUAL_RENDERS:
        agrees = _is_text(data)
    else:
        sniffed = filetype.guess_mime(data)
        agrees = sniffed in _MAGIC_ALIASES.get(declared_mime, frozenset({declared_mime}))
    if not agrees:
        return ServedType(DOWNLOAD_MIME, RenderMode.DOWNLOAD)
    return ServedType(declared_mime, render)


def _extension(filename: str) -> str:
    _, dot, ext = filename.rpartition(".")
    return ext.lower() if dot else ""


async def _restriction(
    owner_id: str, filename: str, data: bytes, render: RenderMode
) -> tuple[LinkAccess, ContentRestriction] | None:
    """Return the widest level these bytes may be served at, and why, when something narrows it."""
    if _extension(filename) in EXECUTABLE_EXTENSIONS:
        return LinkAccess.OWNER, ContentRestriction.EXECUTABLE
    if render is not RenderMode.FRAME_ACTIVE:
        return None
    if _LOOKS_LIKE_CREDENTIAL_FORM.search(data):
        return LinkAccess.OWNER, ContentRestriction.CREDENTIAL_FORM
    if await short_link_repository.count_takedowns(owner_id) >= REPEAT_ABUSE_TAKEDOWNS:
        return LinkAccess.OWNER, ContentRestriction.REPEAT_TAKEDOWNS
    return None


_JPEG_FORMAT = "JPEG"  # pragma: no mutate — Pillow format names are case-insensitive
_BASE64_PADDING = b"="  # pragma: no mutate — unpadded base64 never ends in X
_EXPIRY_SEPARATOR = "."  # pragma: no mutate — a signature never holds a dot


def _jpeg(image: Image.Image) -> bytes | None:
    """Fit image into the preview card and encode it under the size cap; None when it cannot fit."""
    card = image.convert("RGB")
    card.thumbnail(THUMBNAIL_SIZE)
    canvas = Image.new("RGB", THUMBNAIL_SIZE, (24, 24, 27))
    canvas.paste(
        card, ((THUMBNAIL_SIZE[0] - card.width) // 2, (THUMBNAIL_SIZE[1] - card.height) // 2)
    )
    for quality in (85, 70, 55):
        out = io.BytesIO()
        canvas.save(out, format=_JPEG_FORMAT, quality=quality, optimize=True)
        if out.tell() <= THUMBNAIL_MAX_BYTES:
            return out.getvalue()
    return None


def pictures_of(render: RenderMode, data: bytes, box: tuple[int, int]) -> Iterator[Image.Image]:
    """Draw a raster image, or a PDF page by page, each no larger than box; other types and broken files yield none."""
    try:
        if render is RenderMode.IMAGE:
            ImageCodec.probe(data)
            with Image.open(io.BytesIO(data)) as image:
                drawn = ImageOps.exif_transpose(image)
                drawn.thumbnail(box)
                yield drawn
        if render is RenderMode.PDF:
            with pymupdf.open(stream=data) as document:
                for page in document:
                    # Render at the box's size: a huge page at a fixed dpi would allocate its full bitmap.
                    scale = min(box[0] / page.rect.width, box[1] / page.rect.height)
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
                    yield cast("Image.Image", pixmap.pil_image())
    except (pymupdf.FileDataError, OSError, ValueError) as exc:
        # A broken file is still shared and still sent; only its picture is lost.
        log.warning("file.picture_failed", render=render.value, error_type=type(exc).__name__)


def _thumbnail(render: RenderMode, data: bytes) -> bytes | None:
    """Render the preview image of a raster or a PDF's first page; other types get the generated card."""
    picture = next(pictures_of(render, data, THUMBNAIL_SIZE), None)
    return _jpeg(picture) if picture is not None else None


def _size_bucket(size: int) -> ShortLinkSizeBucket:
    return next((name for limit, name in _SIZE_BUCKETS if size < limit), "gte_10mb")


async def _within_quota(owner_id: str, size: int) -> bool:
    if not settings.deployment.enforces_usage_limits:
        return True
    if (
        await short_link_repository.stored_snapshot_bytes(owner_id) + size
        > MAX_STORED_SNAPSHOT_BYTES
    ):
        return False
    now = datetime.now(UTC)  # pragma: no mutate — a naive now is the same instant
    day = analytics_day_start(now).date().isoformat()
    key = PUBLISHED_BYTES_KEY.format(user_id=owner_id, day=day)
    published = await redis_cache.client.incr(key, size)
    await redis_cache.client.expire(key, PUBLISHED_BYTES_TTL_SECONDS)
    return published <= MAX_PUBLISHED_BYTES_PER_DAY


def _rejected(
    owner_id: str,
    target_type: ShortLinkTargetType,
    source: SnapshotSource,
    kind: ServedType,
    reason: PublishRejection,
) -> LinkSnapshot:
    capture(
        UserId(owner_id),
        ShortLinkPublishRejected(target_type=target_type.value, reason=reason.value),
    )
    return LinkSnapshot(
        filename=source.filename,
        mime=kind.mime,
        size_bytes=source.size_bytes,
        render=kind.render,
        rejected=reason,
    )


def _object_key(content_id: str) -> str:
    return f"link_{content_id}"


def _thumbnail_key(content_id: str) -> str:
    return f"link_{content_id}_thumb"


async def publish(
    owner_id: str, target_type: ShortLinkTargetType, source: SnapshotSource
) -> LinkSnapshot:
    """Store source as a new snapshot and describe it; a capped or over-quota file is described, not stored."""
    data = source.data
    if data is None:
        unread = ServedType(DOWNLOAD_MIME, RenderMode.DOWNLOAD)
        return _rejected(owner_id, target_type, source, unread, PublishRejection.TOO_LARGE)
    kind = served_type(source.declared_mime, data)
    size = len(data)
    if size > min(MAX_SNAPSHOT_BYTES, _SIZE_CAPS.get(kind.render, MAX_SNAPSHOT_BYTES)):
        return _rejected(owner_id, target_type, source, kind, PublishRejection.TOO_LARGE)
    if not await _within_quota(owner_id, size):
        return _rejected(owner_id, target_type, source, kind, PublishRejection.QUOTA)
    restriction = await _restriction(owner_id, source.filename, data, kind.render)
    content_id = new_content_id()
    store = link_content_store()
    await store.put(
        owner_id,
        _object_key(content_id),
        data,
        resource_type="raw",
        kind=BlobKind.LINK_SNAPSHOT,
        content_type=kind.mime,
    )
    thumbnail = await asyncio.to_thread(_thumbnail, kind.render, data)
    if thumbnail is not None:
        await store.put(
            owner_id,
            _thumbnail_key(content_id),
            thumbnail,
            resource_type="image",
            kind=BlobKind.LINK_SNAPSHOT,
            content_type="image/jpeg",
        )
    capture(
        UserId(owner_id),
        ShortLinkContentPublished(
            target_type=target_type.value,
            render_mode=kind.render.value,
            size_bucket=_size_bucket(size),
        ),
    )
    if restriction is not None:
        capture(
            UserId(owner_id),
            ShortLinkContentRestricted(
                target_type=target_type.value,
                reason=restriction[1].value,
                max_access=restriction[0].value,
            ),
        )
    return LinkSnapshot(
        filename=source.filename,
        mime=kind.mime,
        size_bytes=size,
        render=kind.render,
        content_id=content_id,
        digest=hashlib.sha256(data).hexdigest(),
        has_thumbnail=thumbnail is not None,
        max_access=restriction[0] if restriction else LinkAccess.PUBLIC,
        restricted_by=restriction[1] if restriction else None,
    )


def unchanged(snapshot: LinkSnapshot | None, source: SnapshotSource) -> bool:
    """Whether source is byte-for-byte the snapshot already published."""
    return (
        snapshot is not None
        and snapshot.digest is not None
        and source.data is not None
        and hashlib.sha256(source.data).hexdigest() == snapshot.digest
    )


async def delete_snapshot(owner_id: str, snapshot: LinkSnapshot) -> None:
    """Remove a snapshot's bytes and preview image from the store."""
    if snapshot.content_id is None:
        return
    store = link_content_store()
    await store.delete(owner_id, _object_key(snapshot.content_id))
    if snapshot.has_thumbnail:
        await store.delete(owner_id, _thumbnail_key(snapshot.content_id))


async def read_snapshot(owner_id: str, content_id: str) -> bytes:
    return await link_content_store().read(owner_id, _object_key(content_id), "")


async def read_thumbnail(owner_id: str, content_id: str) -> bytes:
    return await link_content_store().read(owner_id, _thumbnail_key(content_id), "")


def active_link_content() -> bool:
    """Whether this deployment has a content origin, so HTML runs and files frame in place."""
    return bool(settings.LINK_CONTENT_URL_TEMPLATE and settings.LINK_CONTENT_SIGNING_KEY)


# Without a content origin only text renders in place; HTML shows as its source.
_WITHOUT_ORIGIN: dict[RenderMode, RenderMode] = {RenderMode.FRAME_ACTIVE: RenderMode.TEXT}


def isolates_each_snapshot() -> bool:
    """Whether every snapshot gets a host of its own, the only isolation a PDF can have.

    A self-host serves every snapshot from one host, where one link's PDF could read the next's.
    """
    template = settings.LINK_CONTENT_URL_TEMPLATE
    return template is not None and "{content_id}" in urlsplit(template).netloc


def presented_render(snapshot: LinkSnapshot) -> RenderMode:
    """How the page shows a snapshot on this deployment."""
    if snapshot.render is RenderMode.PDF and not isolates_each_snapshot():
        return RenderMode.DOWNLOAD
    if active_link_content() or snapshot.render is RenderMode.TEXT:
        return snapshot.render
    return _WITHOUT_ORIGIN.get(snapshot.render, RenderMode.DOWNLOAD)


def framed_content(link: ShortLink, now: datetime) -> LinkContent | None:
    """Return what the page loads from the content origin; None when it renders the view alone."""
    snapshot = servable_content(link, now)
    if snapshot is None or snapshot.content_id is None:
        return None
    render = presented_render(snapshot)
    if render in (RenderMode.TEXT, RenderMode.DOWNLOAD):
        return None
    return LinkContent(
        content_id=snapshot.content_id,
        mime=snapshot.mime,
        size_bytes=snapshot.size_bytes,
        render=render,
    )


def content_origin_base(content_id: str) -> str:
    template = settings.LINK_CONTENT_URL_TEMPLATE
    if template is None:
        raise RuntimeError("LINK_CONTENT_URL_TEMPLATE is unset; check active_link_content() first")
    return template.format(content_id=content_id).rstrip("/")


def content_origin_host(content_id: str) -> str:
    return urlsplit(content_origin_base(content_id)).netloc.lower()


def thumbnail_url(content_id: str) -> str:
    return f"{content_origin_base(content_id)}/{THUMBNAIL_PATH}"


def _link_version(link: ShortLink) -> str:
    """Name the link as a token binds to it: slug and last change, so rotating or narrowing voids old tokens."""
    changed = link.updated_at or link.created_at
    return f"{link.slug}:{int(changed.timestamp() * 1000)}"


def _signature(content_id: str, link: ShortLink, expires: str) -> str:
    key = settings.LINK_CONTENT_SIGNING_KEY
    if key is None:
        raise RuntimeError("LINK_CONTENT_SIGNING_KEY is unset; check active_link_content() first")
    message = f"{CONTENT_HMAC_DOMAIN}:{content_id}:{_link_version(link)}:{expires}".encode()
    digest = hmac.new(key.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(_BASE64_PADDING).decode()


def issue_content_url(link: ShortLink, content_id: str, now: datetime) -> tuple[str, datetime]:
    """Sign a URL that loads content_id through link from its origin until the returned time."""
    expires_at = now + timedelta(seconds=CONTENT_TOKEN_TTL_SECONDS)
    expires = str(int(expires_at.timestamp()))
    token = f"{expires}{_EXPIRY_SEPARATOR}{_signature(content_id, link, expires)}"
    return f"{content_origin_base(content_id)}?t={token}", expires_at


def token_valid(link: ShortLink, content_id: str, token: str, now: datetime) -> bool:
    """Whether token was signed for content_id through link as it is now, and has not expired."""
    expires_text, _, signature = token.partition(_EXPIRY_SEPARATOR)  # pragma: no mutate — one dot
    expected = _signature(content_id, link, expires_text)
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return False
    return int(expires_text) > now.timestamp()
