"""Virtual screens, each finer than the last: a window is drawn as finely as the screen it stands on.

GAIA's windows stand on a plain one, where sites see exactly one pixel per CSS pixel and
drawing costs least. A window the user drives moves to the first screen as fine as theirs.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass

from app.browser_host.cdp_mux import CdpCommandError, CdpMux, cdp_call
from app.browser_host.cdp_shapes import TargetWindow
from app.constants.browser import (
    BROWSER_FIT_MAX_SCALE,
    BROWSER_SCREEN_HEIGHT,
    BROWSER_SCREEN_WIDTH,
    BROWSER_VIEWPORT_WIDTH,
)

_PLAIN = 1.0
#: The screens side by side, left to right, by their device pixels per CSS pixel.
_SCALES = (_PLAIN, 2.0, BROWSER_FIT_MAX_SCALE)


def screens_switch(plain: str = "") -> str:
    """Return the launch switch for the screens; plain is what else Chromium is told of GAIA's own."""
    own = f"{{{BROWSER_SCREEN_WIDTH}x{BROWSER_SCREEN_HEIGHT}{plain}}}"
    finer = (
        f"{{{BROWSER_SCREEN_WIDTH * scale:.0f}x{BROWSER_SCREEN_HEIGHT * scale:.0f}"
        f" devicePixelRatio={scale:g}}}"
        for scale in _SCALES[1:]
    )
    return f"--screen-info={own}{''.join(finer)}"


@dataclass(frozen=True, slots=True)
class WindowMove:
    """A window, and the scale of the screen it is to stand on."""

    window: int
    scale: float


class SharpWindows:
    """The windows of one session that stand on a finer screen than GAIA's own."""

    def __init__(self, mux: CdpMux, window_height: int) -> None:
        self._mux = mux
        self._height = window_height
        self._moved: dict[int, float] = {}

    async def settle(self, target_id: str) -> None:
        """Stand a new page's window on GAIA's own screen.

        Chrome opens it on the screen used last, by whoever drives another session.
        """
        await self._stand(await self._window(target_id), _PLAIN)

    async def to_move(self, target_id: str, scale: float) -> WindowMove | None:
        """Return the move that stands a page's window on the first screen as fine as scale, else the finest.

        None when it stands there already.
        """
        window = await self._window(target_id)
        finer = next((at for at in _SCALES if at >= scale), _SCALES[-1])
        return WindowMove(window, finer) if self._moved.get(window, _PLAIN) != finer else None

    async def move(self, to: WindowMove) -> None:
        """Stand a window on its screen."""
        self._moved[to.window] = to.scale
        await self._stand(to.window, to.scale)

    async def home(self) -> None:
        """Bring every window back to GAIA's own screen."""
        while self._moved:
            window = next(iter(self._moved))
            # Refused when the user closed it.
            with suppress(CdpCommandError):
                await self._stand(window, _PLAIN)
            del self._moved[window]

    async def _window(self, target_id: str) -> int:
        reply = await cdp_call(self._mux, "Browser.getWindowForTarget", {"targetId": target_id})
        return TargetWindow.model_validate(reply).window_id

    async def _stand(self, window: int, scale: float) -> None:
        # Two steps: a size sent along with the move is read in the pixels of the screen it leaves.
        for bounds in (
            {"left": _SCALES.index(scale) * BROWSER_SCREEN_WIDTH, "top": 0},
            {"width": BROWSER_VIEWPORT_WIDTH, "height": self._height},
        ):
            await cdp_call(
                self._mux, "Browser.setWindowBounds", {"windowId": window, "bounds": bounds}
            )
