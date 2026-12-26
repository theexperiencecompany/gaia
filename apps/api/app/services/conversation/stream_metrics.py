"""Measure what the events stream sends one connection: its opening frame and every byte after.

Labelled by the surface the client came from, never by a
conversation or a user; a connection's own numbers go on its request's wide event.
Every series is created at zero when the API starts, so a surface's first stream is an increase.
"""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Final

from prometheus_client import Counter, Histogram

from app.utils.prometheus_registry import register_once
from shared.py.analytics.catalog.attribution import EntrySurface
from shared.py.wide_events import log

_KB: Final = 1024
_MB: Final = 1024 * _KB

#: Edges at the sizes a screen is judged by: 100 KB, 1 MB, 5 MB and 20 MB.
_OPENING_FRAME_BUCKETS: Final[tuple[float, ...]] = (
    _KB,
    10 * _KB,
    100 * _KB,
    500 * _KB,
    _MB,
    2 * _MB,
    5 * _MB,
    10 * _MB,
    20 * _MB,
)

#: How an SSE line that carries a frame starts; a keepalive is a comment.
_FRAME_LINE: Final = "data: "

_LABELS: Final = ("surface",)

OPENING_FRAME_BYTES = register_once(
    "gaia_conversation_events_opening_frame_bytes",
    lambda: Histogram(
        name="gaia_conversation_events_opening_frame_bytes",
        documentation="Bytes of the screen frame an events stream opens on, by surface",
        labelnames=_LABELS,
        buckets=_OPENING_FRAME_BUCKETS,
    ),
)

STREAM_BYTES_TOTAL = register_once(
    "gaia_conversation_events_stream_bytes_total",
    lambda: Counter(
        name="gaia_conversation_events_stream_bytes_total",
        documentation="Bytes the events stream handed the server for its clients, by surface",
        labelnames=_LABELS,
    ),
)


def create_events_stream_series() -> None:
    """Create every surface's series at zero, so its first stream is visible."""
    for surface in EntrySurface:
        OPENING_FRAME_BYTES.labels(surface.value)
        STREAM_BYTES_TOTAL.labels(surface.value)


async def metered(lines: AsyncGenerator[str], surface: EntrySurface) -> AsyncGenerator[bytes]:
    """Yield a stream's SSE lines as bytes, counting each line and the opening frame once the server took it.

    The request's wide event gets the opening frame's bytes then, and the frames taken when
    the stream closes. Taken by the server is all this can know: not that the client read it.
    """
    frames = 0
    try:
        async with aclosing(lines):
            async for line in lines:
                sent = line.encode()
                yield sent
                # Asked for the next line, so the server took this one; a send that failed never gets here.
                STREAM_BYTES_TOTAL.labels(surface.value).inc(len(sent))
                if line.startswith(_FRAME_LINE):
                    if not frames:
                        OPENING_FRAME_BYTES.labels(surface.value).observe(len(sent))
                        log.set_ns("conversation", opening_frame_bytes=len(sent))
                    frames += 1
    finally:
        log.set_ns("conversation", frames=frames)
