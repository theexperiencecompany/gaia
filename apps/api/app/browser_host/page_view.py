"""GAIA's script in the live page (page_view.js), and what it answers.

It lives in an isolated world, made again whenever the page opens another document.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from app.browser_host.cdp_mux import CdpCommandError, CdpMux, cdp_call
from app.browser_host.cdp_shapes import Evaluation, IsolatedWorld

_WORLD = "gaia-view"
_SCRIPT = (Path(__file__).parent / "page_view.js").read_text(encoding="utf-8")

#: How the page is pictured: without its stuck parts, or with every link as pointed at; None as it is.
PageDress = Literal["ahead", "hover"]
#: x, y, width and height on screen, in page CSS pixels.
ScreenBox = tuple[int, int, int, int]


class Moved(BaseModel):
    """Where the page stands after a move, and the engine's clock then: pictures after it show it."""

    model_config = ConfigDict(frozen=True)

    y: float
    at: float
    #: What it did to the page: a new place is always painted, a new look may have been before this answer, and none never is.
    change: Literal["place", "look", "none"]


class Place(BaseModel):
    """Where the page stands and how tall it is."""

    model_config = ConfigDict(frozen=True)

    y: float
    height: float


class PageLook(BaseModel):
    """What a viewer needs to answer the user by itself; hover holds what to picture as pointed at."""

    model_config = ConfigDict(frozen=True)

    stuck: list[ScreenBox]
    hits: list[tuple[int, int, int, int, str, bool, bool]]
    scrollers: list[ScreenBox]
    fields: list[dict[str, JsonValue]]
    #: Each line of a link has its own box; the last number says which link it is of.
    hover: list[tuple[int, int, int, int, bool, int]]


class PageScriptError(RuntimeError):
    """GAIA's own script failed in the page."""


class PageView:
    """GAIA's script in one page, over one viewer's session on it."""

    def __init__(self, mux: CdpMux, target_id: str, page_session: str) -> None:
        self._mux = mux
        self._target_id = target_id
        self.page_session = page_session
        self._world: int | None = None

    def new_document(self) -> None:
        """Forget the last document's world: the next question makes one in this one."""
        self._world = None

    async def _ask(self, call: str, *, by_value: bool = True) -> Evaluation:
        if self._world is None:
            made = await cdp_call(
                self._mux,
                "Page.createIsolatedWorld",
                {"frameId": self._target_id, "worldName": _WORLD},
                session_id=self.page_session,
            )
            self._world = IsolatedWorld.model_validate(made).execution_context_id
        try:
            reply = await cdp_call(
                self._mux,
                "Runtime.evaluate",
                {
                    "expression": call,
                    "contextId": self._world,
                    "returnByValue": by_value,
                    "awaitPromise": True,
                },
                session_id=self.page_session,
            )
        except CdpCommandError:
            # The document went away with its world; the next question is to the new one.
            self._world = None
            raise
        evaluation = Evaluation.model_validate(reply)
        if evaluation.exception_details is not None:
            raise PageScriptError(call.split("(", 1)[0])
        return evaluation

    async def ready(self) -> bool:
        """Put the script in the page; False while the page has no body to look at."""
        if self._world is not None:
            there = await self._ask("!!globalThis.view")
            if there.result.value is True:
                return True
        return (await self._ask(_SCRIPT)).result.value is True

    async def place(self) -> Place:
        """Read where the page stands and how tall it is."""
        return Place.model_validate((await self._ask("view.place()")).result.value)

    async def go_to(self, y: float, dress: PageDress | None) -> Moved:
        """Scroll the page, dressed for its picture."""
        call = f"view.goTo({y}, {json.dumps(dress)})"
        return Moved.model_validate((await self._ask(call)).result.value)

    async def dress(self, dress: PageDress | None) -> Moved:
        """Change how the page is pictured where it stands."""
        call = f"view.dress({json.dumps(dress)})"
        return Moved.model_validate((await self._ask(call)).result.value)

    async def look(self) -> PageLook:
        """Read what a viewer needs to answer the user by itself."""
        return PageLook.model_validate((await self._ask("view.look()")).result.value)

    async def pointable(self) -> str | None:
        """Return the engine's handle on the elements the last look wants pictured as pointed at."""
        return (await self._ask("view.pointable()", by_value=False)).result.object_id

    async def ask_hover_again(self, indexes: list[int] | None = None) -> None:
        """Let these ask for their hover look once more; None when none were pictured at all."""
        await self._ask(f"view.askAgain({json.dumps(indexes)})")

    async def focus(self, field_id: int) -> bool:
        """Put the caret in a field, if it is not there; False when the field is gone."""
        return (await self._ask(f"view.focus({field_id})")).result.value is True
