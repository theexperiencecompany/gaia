"""Which page is held at which viewer's size, when two pages, or one page twice, are watched at once."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from app.browser_host.cdp_mux import CdpCommandError
from app.browser_host.page_fit import PageFit, Viewport
from app.constants.browser import BROWSER_FIT_MAX_PX, BROWSER_FIT_MAX_SCALE, BROWSER_FIT_MIN_PX
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_FIT = "Emulation.setDeviceMetricsOverride"
_UNFIT = "Emulation.clearDeviceMetricsOverride"
_SCROLLBARS = "Emulation.setScrollbarsHidden"
_PHONE = Viewport(width=390, height=700, scale=2)
_TABLET = Viewport(width=800, height=1000)
_ON_PHONE_PAGE = "host on phone page"


def _fit(mux: FakeMux) -> PageFit:
    async def _host_session(target_id: str) -> str:
        return f"host on {target_id}"

    return PageFit(cast(Any, mux), _host_session, None)


async def _held() -> tuple[PageFit, FakeMux]:
    mux = FakeMux()
    fit = _fit(mux)
    await fit.give_to_user()
    await fit.ask("phone", "phone page", _PHONE)
    await fit.ask("tablet", "tablet page", _TABLET)
    mux.calls.clear()
    return fit, mux


async def test_a_page_is_sized_only_while_the_user_holds_the_browser() -> None:
    mux = FakeMux()
    fit = _fit(mux)

    await fit.ask("phone", "phone page", _PHONE)
    assert (fit.applied("phone page"), mux.calls) == (None, [])

    await fit.give_to_user()
    assert fit.applied("phone page") == _PHONE
    # In this order, and never as a mobile device: GAIA's desktop identity does not change.
    assert mux.calls == [
        (_SCROLLBARS, {"hidden": True}, _ON_PHONE_PAGE),
        (
            _FIT,
            {"width": 390, "height": 700, "deviceScaleFactor": 2, "mobile": False},
            _ON_PHONE_PAGE,
        ),
    ]


async def test_one_viewer_leaving_gives_back_its_own_page_and_no_other() -> None:
    fit, mux = await _held()

    await fit.leave("phone", "phone page")

    assert (fit.applied("phone page"), fit.applied("tablet page")) == (None, _TABLET)
    # One pixel per CSS pixel again, at whatever size is its own: the engine itself paints at twice that.
    assert mux.calls == [
        (_UNFIT, None, _ON_PHONE_PAGE),
        (
            _FIT,
            {"width": 0, "height": 0, "deviceScaleFactor": 1, "mobile": False},
            _ON_PHONE_PAGE,
        ),
        (_SCROLLBARS, {"hidden": False}, _ON_PHONE_PAGE),
    ]


@pytest.mark.parametrize("goes", ["leave", "forget"])
async def test_a_viewer_that_went_is_not_sized_for_at_the_next_handoff(goes: str) -> None:
    fit, mux = await _held()

    if goes == "leave":
        await fit.leave("phone", "phone page")
    else:
        fit.forget("phone", "phone page")
        assert (fit.applied("phone page"), mux.calls) == (None, [])
    await fit.give_to_agent()
    await fit.give_to_user()

    assert (fit.applied("phone page"), fit.applied("tablet page")) == (None, _TABLET)


async def test_a_viewer_leaving_a_page_gaia_already_took_back_undoes_nothing() -> None:
    fit, mux = await _held()
    await fit.give_to_agent()
    mux.calls.clear()

    await fit.leave("phone", "phone page")

    assert mux.calls == []


async def test_a_size_asked_for_after_gaia_took_the_browser_back_waits_for_the_next_handoff() -> (
    None
):
    fit, mux = await _held()
    await fit.give_to_agent()
    mux.calls.clear()

    await fit.ask("phone", "phone page", _TABLET)

    assert (fit.applied("phone page"), mux.calls) == (None, [])
    assert fit.user_holds is False


async def test_a_desktop_viewer_that_never_asked_for_a_size_leaves_quietly() -> None:
    fit, mux = await _held()

    await fit.leave("desktop", "desktop page")
    fit.forget("desktop", "desktop page")

    assert mux.calls == []


async def test_a_resize_under_way_as_gaia_takes_over_never_lands_after_it() -> None:
    """The page GAIA then worked on kept the phone's size, with nothing left to undo it."""
    fit, mux = await _held()
    answer, resizing, may_resize = mux.send_raw, asyncio.Event(), asyncio.Event()

    async def _slow(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == _SCROLLBARS and params == {"hidden": True}:
            resizing.set()
            await may_resize.wait()
        return await answer(method, params, session_id)

    cast(Any, mux).send_raw = _slow
    turned = asyncio.create_task(fit.ask("phone", "phone page", _TABLET))
    await resizing.wait()
    taken = asyncio.create_task(fit.give_to_agent())
    await asyncio.sleep(0)
    may_resize.set()
    await asyncio.gather(turned, taken)

    # The turned phone's size, then its page's own, and the tablet's page's own.
    assert _sizes(mux) == [_TABLET.width, None, None]
    assert fit.applied("phone page") is None


@pytest.mark.parametrize("fails", [_UNFIT, _SCROLLBARS])
async def test_a_page_not_given_its_size_back_is_tried_again_at_the_next_takeover(
    fails: str,
) -> None:
    fit, mux = await _held()
    answer = mux.send_raw

    async def _failing(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == fails:
            raise CdpCommandError({"message": "not now"})
        return await answer(method, params, session_id)

    cast(Any, mux).send_raw = _failing
    with pytest.raises(CdpCommandError):
        await fit.give_to_agent()
    cast(Any, mux).send_raw = answer
    mux.calls.clear()

    await fit.give_to_agent()

    assert (_UNFIT, None, _ON_PHONE_PAGE) in mux.calls
    assert (_SCROLLBARS, {"hidden": False}, _ON_PHONE_PAGE) in mux.calls


@pytest.mark.parametrize("fails", [_FIT, _SCROLLBARS])
async def test_a_size_the_page_refused_is_asked_for_again_at_the_next_handoff(fails: str) -> None:
    mux = FakeMux()
    fit = _fit(mux)
    await fit.ask("phone", "page", _PHONE)
    answer = mux.send_raw

    async def _failing(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == fails:
            raise CdpCommandError({"message": "not now"})
        return await answer(method, params, session_id)

    cast(Any, mux).send_raw = _failing
    with pytest.raises(CdpCommandError):
        await fit.give_to_user()
    cast(Any, mux).send_raw = answer
    mux.calls.clear()

    await fit.give_to_user()
    await fit.give_to_user()

    # Once it is taken, it is not asked for again.
    assert _sizes(mux) == [_PHONE.width]


async def test_a_page_that_closes_as_it_is_given_its_size_back_ends_quietly() -> None:
    fit, mux = await _held()
    answer = mux.send_raw

    async def _closes(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        fit.forget("phone", "phone page")
        return await answer(method, params, session_id)

    cast(Any, mux).send_raw = _closes
    await fit.leave("phone", "phone page")

    assert fit.applied("phone page") is None


async def _shared() -> tuple[PageFit, FakeMux]:
    """Return one page a phone and a tablet both watch, the tablet having opened it last."""
    mux = FakeMux()
    fit = _fit(mux)
    await fit.give_to_user()
    await fit.ask("phone", "page", _PHONE)
    await fit.ask("tablet", "page", _TABLET)
    mux.calls.clear()
    return fit, mux


def _sizes(mux: FakeMux) -> list[int | None]:
    """Return each width the page was given, None for its own."""
    return [
        params["width"] if params else None
        for method, params, _ in mux.calls
        if method == _UNFIT or (method == _FIT and params and params["width"])
    ]


@pytest.mark.regression
async def test_a_page_two_screens_show_has_the_size_of_the_one_using_it() -> None:
    """Each held the page at its own size, so neither ever got a picture of the size it waited for."""
    fit, mux = await _shared()
    assert fit.applied("page") == _TABLET

    await fit.used_by("phone", "page")
    await fit.used_by("phone", "page")
    assert fit.applied("page") == _PHONE

    # Once, and through no viewer's session: two sessions' overrides of one page undo each other.
    assert _sizes(mux) == [_PHONE.width]
    assert {session for _, _, session in mux.calls} == {"host on page"}


async def test_a_laptop_using_the_page_gives_it_its_own_size_until_the_phone_is_used_again() -> (
    None
):
    fit, mux = await _shared()

    await fit.used_by("laptop", "page")
    assert fit.applied("page") is None
    await fit.used_by("phone", "page")
    assert fit.applied("page") == _PHONE

    assert _sizes(mux) == [None, _PHONE.width]


async def test_the_page_takes_the_size_of_whoever_still_watches_once_its_user_leaves() -> None:
    fit, mux = await _shared()

    await fit.leave("phone", "page")
    assert fit.applied("page") == _TABLET

    await fit.leave("tablet", "page")
    assert fit.applied("page") is None


async def test_a_phone_turned_after_the_laptop_was_used_has_the_page_again() -> None:
    fit, _ = await _shared()
    await fit.used_by("laptop", "page")

    await fit.ask("phone", "page", _PHONE)

    assert fit.applied("page") == _PHONE


@pytest.mark.parametrize("goes", ["leave", "forget"])
async def test_once_its_user_is_gone_the_page_has_the_size_of_the_screen_used_before(
    goes: str,
) -> None:
    fit, _ = await _shared()
    await fit.used_by("phone", "page")
    await fit.used_by("laptop", "page")

    if goes == "leave":
        await fit.leave("laptop", "page")
    else:
        fit.forget("laptop", "page")
        await fit.give_to_user()

    assert fit.applied("page") == _PHONE


async def test_the_next_handoff_gives_the_page_the_size_of_the_screen_used_last() -> None:
    fit, mux = await _shared()
    await fit.used_by("phone", "page")
    await fit.give_to_agent()
    assert fit.applied("page") is None

    await fit.give_to_user()

    assert fit.applied("page") == _PHONE
    await fit.leave("phone", "page")
    assert fit.applied("page") == _TABLET


async def test_a_viewer_that_leaves_without_having_used_the_page_changes_nothing() -> None:
    fit, mux = await _shared()
    await fit.used_by("phone", "page")
    mux.calls.clear()

    await fit.leave("tablet", "page")

    assert (fit.applied("page"), mux.calls) == (_PHONE, [])


@pytest.mark.parametrize(
    ("asked", "held"),
    [
        ((1, 99999, 0.5), (BROWSER_FIT_MIN_PX, BROWSER_FIT_MAX_PX, 1)),
        ((390, 700, 1.5), (390, 700, 1.5)),
        ((390, 700, 3), (390, 700, BROWSER_FIT_MAX_SCALE)),
    ],
)
def test_a_screen_is_held_to_what_a_page_can_be_laid_out_and_drawn_at(
    asked: tuple[int, int, float], held: tuple[int, int, float]
) -> None:
    width, height, scale = asked
    viewport = Viewport(width=width, height=height, scale=scale)

    assert (viewport.width, viewport.height, viewport.scale) == held
