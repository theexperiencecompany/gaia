"""The mouse pointer a laptop's viewer sees over the page: the page's own, sent only when it changes."""

from __future__ import annotations

from typing import Any, cast

import pytest

from app.browser_host import pointer_shape, viewer_notices
from app.browser_host.cdp_mux import CdpCommandError
from tests.unit.browser_host.conftest import FakeMux
from tests.unit.browser_host.test_screencast import _Run, _settle

pytestmark = pytest.mark.unit


def _at(x: float, y: float) -> str:
    return f"{pointer_shape._SHAPE_SCRIPT}({float(x)}, {float(y)})"


def _over(run: _Run, x: float, y: float, shape: object) -> None:
    run.mux.evaluations[_at(x, y)] = {"result": {"value": shape}}


def _shapes(run: _Run) -> list[str]:
    return [m["shape"] for m in run.viewer.sent if m["type"] == "pointer"]


@pytest.fixture(autouse=True)
def _read_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(viewer_notices, "_SHAPE_READ_INTERVAL_SECONDS", 0)


async def _move(run: _Run, x: float, y: float) -> None:
    run.viewer.say(type="mouse", event="mouseMoved", x=x, y=y)
    await _settle()


async def test_a_mouse_is_sent_the_shape_under_it_each_time_it_changes() -> None:
    run = _Run()
    _over(run, 1, 1, "default")
    _over(run, 2, 2, "pointer")
    _over(run, 3, 3, "pointer")
    _over(run, 4, 4, "text")
    await run.start()

    for at in (1, 2, 3, 4, 1):
        await _move(run, at, at)

    assert _shapes(run) == ["pointer", "text", "default"]
    run.viewer.leave()
    await run.finish()


async def test_a_page_that_changes_under_a_still_mouse_changes_its_shape() -> None:
    """After a link was followed, the hand stayed over the new page until the mouse moved."""
    run = _Run()
    _over(run, 2, 2, "pointer")
    await run.start()
    run.frame("<before any move>")
    await _move(run, 2, 2)

    _over(run, 2, 2, "text")
    run.frame("<next page>")
    await _settle()

    assert _shapes(run) == ["pointer", "text"]
    run.viewer.leave()
    await run.finish()


async def test_a_phone_has_no_mouse_to_shape() -> None:
    run = _Run()
    _over(run, 2, 2, "pointer")
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    run.viewer.say(type="mouse", event="mousePressed", x=2, y=2)
    await _settle()

    assert _shapes(run) == []
    run.viewer.leave()
    await run.finish()


async def test_a_page_that_cannot_answer_keeps_the_shape_until_the_next_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    _over(run, 2, 2, "pointer")
    answer = run.mux.send_raw

    async def _between_pages(
        method: str, params: Any = None, session_id: Any = None
    ) -> dict[str, Any]:
        if params and params.get("expression") == _at(1, 1):
            raise CdpCommandError({"message": "Execution context was destroyed"})
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _between_pages)
    await run.start()

    await _move(run, 1, 1)
    await _move(run, 2, 2)

    assert _shapes(run) == ["pointer"]
    run.viewer.leave()
    await run.finish()


async def test_the_shape_follows_to_the_tab_the_view_moves_to() -> None:
    run = _Run(pages=["t1", "t2"])
    _over(run, 1, 1, "default")
    _over(run, 2, 2, "pointer")
    await run.start()
    await _move(run, 2, 2)

    run.host.move_focus("t2")
    await run.attached(2)
    await _settle()
    await _move(run, 1, 1)

    assert _shapes(run) == ["pointer", "default"]
    run.viewer.leave()
    await run.finish()


@pytest.mark.parametrize(
    ("reply", "shape"),
    [
        ({"result": {"value": "zoom-in"}}, "zoom-in"),
        ({"result": {"value": "x;background:url(evil)"}}, "default"),
        ({"result": {"value": ""}}, "default"),
        ({"result": {"value": None}}, "default"),
        ({"result": {"value": "text"}, "exceptionDetails": {"text": "Uncaught"}}, "default"),
    ],
)
async def test_only_a_plain_keyword_from_the_page_reaches_the_viewers_style(
    reply: dict[str, Any], shape: str
) -> None:
    mux = FakeMux()
    mux.evaluations[_at(5, 6)] = reply

    assert await pointer_shape.read_pointer_shape(cast(Any, mux), "s1", 5.0, 6.0) == shape
    asked = {"expression": _at(5, 6), "returnByValue": True}
    assert mux.calls == [("Runtime.evaluate", asked, "s1")]
