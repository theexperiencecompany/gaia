"""Which virtual screen a session's windows stand on while the user drives, and after."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.browser_host.cdp_mux import CdpCommandError
from app.browser_host.page_fit import PageFit, Viewport
from app.browser_host.sharp_windows import SharpWindows
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_WINDOW = "Browser.getWindowForTarget"
_BOUNDS = "Browser.setWindowBounds"
_FIT = "Emulation.setDeviceMetricsOverride"
_UNFIT = "Emulation.clearDeviceMetricsOverride"


def _screens() -> tuple[PageFit, FakeMux]:
    mux = FakeMux({_WINDOW: {"windowId": 7}})

    async def _host_session(target_id: str) -> str:
        return f"host on {target_id}"

    return PageFit(cast(Any, mux), _host_session, SharpWindows(cast(Any, mux), 880)), mux


def _bounds(mux: FakeMux) -> list[dict[str, int]]:
    return [params["bounds"] for method, params, _ in mux.calls if params and method == _BOUNDS]


@pytest.mark.parametrize(("scale", "left"), [(1.5, 1920), (2, 1920), (2.6, 3840), (3, 3840)])
async def test_a_window_stands_on_the_first_screen_as_fine_as_its_viewers(
    scale: float, left: int
) -> None:
    fit, mux = _screens()
    await fit.give_to_user()

    await fit.ask("viewer", "page", Viewport(width=390, height=700, scale=scale))

    assert _bounds(mux) == [{"left": left, "top": 0}, {"width": 1280, "height": 880}]
    # Its viewer's width before the window moves, and another size after: Chrome pushes the old one else.
    steps = [
        params.get("height") if method == _FIT else method
        for method, params, _ in mux.calls
        if params and method in {_FIT, _BOUNDS}
    ]
    assert steps == [701, _BOUNDS, _BOUNDS, 700]


async def test_a_plain_screen_moves_nothing() -> None:
    fit, mux = _screens()
    await fit.give_to_user()

    await fit.ask("viewer", "page", Viewport(width=1200, height=700, scale=1))
    await fit.give_to_agent()

    assert _bounds(mux) == []


async def test_a_window_moves_once_and_is_home_before_gaias_pages_get_their_size_back() -> None:
    fit, mux = _screens()
    await fit.give_to_user()
    await fit.ask("viewer", "page", Viewport(width=390, height=700, scale=3))
    await fit.ask("viewer", "page", Viewport(width=700, height=390, scale=3))
    assert len(_bounds(mux)) == 2
    mux.calls.clear()

    await fit.give_to_agent()

    assert _bounds(mux) == [{"left": 0, "top": 0}, {"width": 1280, "height": 880}]
    methods = [method for method, _, _ in mux.calls]
    assert methods.index(_BOUNDS) < methods.index(_UNFIT)
    mux.calls.clear()
    await fit.give_to_agent()
    assert _bounds(mux) == []


async def test_a_window_the_user_closed_does_not_keep_the_browser_from_gaia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fit, mux = _screens()
    await fit.give_to_user()
    await fit.ask("viewer", "page", Viewport(width=390, height=700, scale=3))
    send = mux.send_raw

    async def _closed(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == _BOUNDS:
            raise CdpCommandError({"message": "Browser window not found"})
        return await send(method, params, session_id)

    monkeypatch.setattr(mux, "send_raw", _closed)

    await fit.give_to_agent()

    assert fit.applied("page") is None


async def test_without_the_screens_a_page_is_drawn_no_finer_than_the_build_can() -> None:
    mux = FakeMux()

    async def _host_session(_target_id: str) -> str:
        return "host"

    fit = PageFit(cast(Any, mux), _host_session, None)
    await fit.give_to_user()

    await fit.ask("viewer", "page", Viewport(width=390, height=700, scale=3))

    applied = fit.applied("page")
    assert applied is not None
    assert applied.scale == 2
    assert _bounds(mux) == []
