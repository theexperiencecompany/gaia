"""How the page's links and buttons look under the mouse, pictured all at once ahead of time.

Chrome can draw an element as if the mouse were on it without telling the page, so each look
is on the viewer's side before the user points at anything.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from pydantic import JsonValue

from app.browser_host.cdp_mux import CdpCommandError, CdpFrame, CdpMux, cdp_call
from app.browser_host.cdp_shapes import ObjectProperties, RequestedNode
from app.browser_host.live_pictures import PixelBox, hover_looks
from app.browser_host.page_view import PageLook, PageView

if TYPE_CHECKING:
    from PIL.Image import Image

#: Gives the first picture painted after a moment, of the page at a place.
PictureSince = Callable[[float, float], Awaitable[bytes]]


class HoverLooks:
    """Takes the hover looks of one page, over one viewer's session on it."""

    def __init__(self, mux: CdpMux, view: PageView) -> None:
        self._mux = mux
        self._view = view
        #: The elements the next picture points at, as Chrome names them.
        self._nodes: list[int] = []
        #: Chrome names no node of a document until asked for it once.
        self._document_known = False

    def new_document(self) -> None:
        """Forget the last document."""
        self._document_known = False

    async def _ask(self, method: str, **params: object) -> CdpFrame:
        return await cdp_call(self._mux, method, params, session_id=self._view.page_session)

    async def prepare(self) -> None:
        """Have Chrome name the elements the last look wants pictured: slow on a large page, and unseen by it."""
        if not self._document_known:
            for method in ("DOM.enable", "CSS.enable", "DOM.getDocument"):
                await self._ask(method)
            self._document_known = True
        self._nodes = []
        handle = await self._view.pointable()
        if handle is None:
            return
        listed = ObjectProperties.model_validate(
            await self._ask("Runtime.getProperties", objectId=handle, ownProperties=True)
        )
        named = await asyncio.gather(
            *(self._ask("DOM.requestNode", objectId=each) for each in listed.element_handles()),
            return_exceptions=True,
        )
        # One that left the page since has no node, and no look to take.
        self._nodes = [
            RequestedNode.model_validate(node).node_id for node in named if isinstance(node, dict)
        ]

    async def _point_at_all(self, states: list[str]) -> None:
        for failed in await asyncio.gather(
            *(
                self._ask("CSS.forcePseudoState", nodeId=node, forcedPseudoClasses=states)
                for node in self._nodes
            ),
            return_exceptions=True,
        ):
            if isinstance(failed, BaseException) and not isinstance(failed, CdpCommandError):
                raise failed

    async def picture(self, picture_since: PictureSince) -> bytes:
        """Return the page with the mouse on all of them at once; whoever asked puts its dress back."""
        try:
            await self._view.dress("hover")
            await self._point_at_all(["hover"])
            dressed = await self._view.dress("hover")
            return await picture_since(dressed.at, dressed.y)
        finally:
            await self._point_at_all([])

    async def differing(
        self, look: PageLook, shown: Image, pointed_at: bytes, scale: float
    ) -> tuple[list[JsonValue], bytes]:
        """Return each look that differs from what is shown, and their pictures end to end."""
        areas: list[PixelBox] = [
            (
                round((x - 1) * scale),
                round((y - 1) * scale),
                round((x + width + 1) * scale),
                round((y + height + 1) * scale),
            )
            for x, y, width, height, *_ in look.hover
        ]
        looks = await asyncio.to_thread(hover_looks, shown, pointed_at, areas)
        asked, taken = ({at[5] for at in look.hover}, {look.hover[one.index][5] for one in looks})
        if without := sorted(asked - taken):
            await self._view.ask_hover_again(without)
        header: list[JsonValue] = [
            {
                "box": [
                    one.area[0] / scale,
                    one.area[1] / scale,
                    (one.area[2] - one.area[0]) / scale,
                    (one.area[3] - one.area[1]) / scale,
                ],
                "stuck": look.hover[one.index][4],
                "of": look.hover[one.index][5],
                "bytes": len(one.jpeg),
            }
            for one in looks
        ]
        return header, b"".join(one.jpeg for one in looks)
