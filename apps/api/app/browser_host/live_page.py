"""What every viewer of one page shares: the page is one, so its stills and its input are taken one at a time."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import math

from app.browser_host.page_fit import Viewport


@dataclass(slots=True, weakref_slot=True)
class LivePage:
    """One page under one or more live views, kept for as long as one of them streams it."""

    #: Held by a still or an input: the engine rescales the page for a still, so a tap then lands elsewhere.
    free: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: The last still the engine gave.
    still: str | None = None
    #: The last one that was of the page's size then, that size, and when it was asked for:
    #: a viewer whose stream has brought nothing since needs no other.
    sharp: tuple[str, Viewport, float] | None = None
    #: Until when a frame may be one the still set off, in every viewer's stream.
    echoes_until: float = -math.inf
    #: Until when what the page paints answers the user, who is shown it before it is sharpened.
    answering_until: float = -math.inf
