"""The host's own reads of the page the user sees, against a fake engine."""

from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
import json
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from app.browser_host import page_reads
from app.browser_host.cdp_mux import CDPTimeoutError
from app.browser_host.page_reads import (
    PageScriptError,
    photograph,
    read_fields,
    read_load,
    restore_fields,
)
from app.browser_host.sleeping import PageSleeper
from app.browser_host.wire import FieldValue, PageLoad
from app.constants.browser import BROWSER_SHOT_QUALITY, BROWSER_SHOT_WIDTH
from tests.unit.browser_host.conftest import FakeMux, make_host, make_session

pytestmark = pytest.mark.unit

_OWN_PAGE = {"targetInfos": [{"targetId": "t1", "type": "page", "browserContextId": "ctx1"}]}


def _engine(evaluated: dict[str, Any] | None = None) -> FakeMux:
    return FakeMux(
        responses={
            "Target.getTargets": _OWN_PAGE,
            "Runtime.evaluate": evaluated if evaluated is not None else {"result": {}},
        }
    )


async def test_the_fields_are_read_on_the_session_s_own_page_by_value() -> None:
    engine = _engine({"result": {"value": [{"label": "Email", "value": "a@b.test"}]}})
    session = make_session(mux=engine)

    fields = await read_fields(make_host(mux=engine), session)

    assert fields == [FieldValue(label="Email", value="a@b.test")]
    method, params, page = engine.calls[-1]
    assert method == "Runtime.evaluate"
    assert params is not None
    assert params["returnByValue"] is True
    assert page == "host-page"


async def test_recorded_fields_are_put_back_by_their_labels() -> None:
    engine = _engine({"result": {"value": 2}})
    fields = [FieldValue(label="Name", value="Ada"), FieldValue(label="City", value="O'Hare")]

    restored = await restore_fields(make_host(mux=engine), make_session(mux=engine), fields)

    assert restored == 2
    expression = engine.params_for("Runtime.evaluate")[0]
    assert expression is not None
    sent = expression["expression"]
    assert sent.endswith(f"({json.dumps([f.model_dump() for f in fields], separators=(',', ':'))})")


async def test_the_load_reads_the_page_s_url_error_code_and_status() -> None:
    engine = _engine(
        {"result": {"value": {"url": "chrome-error://x", "error_code": "ERR_X", "status": 0}}}
    )

    load = await read_load(make_host(mux=engine), make_session(mux=engine))

    assert load == PageLoad(url="chrome-error://x", error_code="ERR_X", status=0)


async def test_a_script_that_throws_on_the_page_is_a_page_script_error() -> None:
    engine = _engine(
        {
            "result": {"type": "object", "subtype": "error"},
            "exceptionDetails": {"text": "Uncaught ReferenceError"},
        }
    )

    with pytest.raises(PageScriptError, match="^Uncaught ReferenceError$"):
        await read_load(make_host(mux=engine), make_session(mux=engine))


def _photographed() -> FakeMux:
    engine = _engine()
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 0, "pageY": 0, "clientWidth": 512, "clientHeight": 300}
    }
    engine.responses["Page.captureScreenshot"] = {"data": base64.b64encode(b"jpeg").decode()}
    return engine


async def test_the_photo_is_the_visible_area_at_the_step_photo_width() -> None:
    engine = _engine()
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 5, "pageY": 600, "clientWidth": 512, "clientHeight": 300}
    }
    engine.responses["Page.captureScreenshot"] = {"data": base64.b64encode(b"jpeg").decode()}

    session = make_session(mux=engine)

    shot = await photograph(make_host(mux=engine), session)

    assert shot == b"jpeg"
    assert engine.params_for("Page.captureScreenshot") == [
        {
            "format": "jpeg",
            "quality": BROWSER_SHOT_QUALITY,
            "clip": {
                "x": 5,
                "y": 600,
                "width": 512,
                "height": 300,
                "scale": BROWSER_SHOT_WIDTH / 512,
            },
        }
    ]
    # Never over a session of its own: Chrome then dropped the page's size, and photos came out 3 times as wide.
    own = await session.questions.watch("t1")
    taken = ("Page.getLayoutMetrics", "Page.captureScreenshot")
    assert [s for m, _, s in engine.calls if m in taken] == [own, own]


async def test_a_zero_width_viewport_is_photographed_without_dividing_by_zero() -> None:
    engine = _engine()
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 0, "pageY": 0, "clientWidth": 0, "clientHeight": 0}
    }
    engine.responses["Page.captureScreenshot"] = {"data": ""}

    await photograph(make_host(mux=engine), make_session(mux=engine))

    shot = engine.params_for("Page.captureScreenshot")[0]
    assert shot is not None
    assert shot["clip"]["scale"] == BROWSER_SHOT_WIDTH


@pytest.mark.parametrize(
    ("since", "photos"),
    [
        ({}, 1),
        ({"last_happened": (2.0, 1.0)}, 2),
        ({"last_happened": (1.0, 2.0)}, 2),
        ({"asleep": False}, 2),
    ],
    ids=["nothing happened", "acted on", "something loaded", "still running"],
)
async def test_a_sleeping_page_is_photographed_again_only_once_something_happened(
    since: dict[str, object], photos: int
) -> None:
    engine = _photographed()
    session = make_session(mux=engine)
    sleeper = MagicMock(asleep=True, last_happened=(1.0, 1.0))
    session.sleeper = cast(PageSleeper, sleeper)
    host = make_host(mux=engine)

    first = await photograph(host, session)
    sleeper.configure_mock(**since)
    again = await photograph(host, session)

    assert first == again == b"jpeg"
    assert len(engine.params_for("Page.captureScreenshot")) == photos


async def test_another_tab_is_always_photographed() -> None:
    engine = _photographed()
    session = make_session(mux=engine)
    session.sleeper = cast(PageSleeper, MagicMock(asleep=True, last_happened=(1.0, 1.0)))
    host = make_host(mux=engine)
    await photograph(host, session)
    session.focused_target_id = "another-tab"

    for _ in range(2):
        await photograph(host, session)

    assert len(engine.params_for("Page.captureScreenshot")) == 3


_READS: dict[str, Callable[..., Awaitable[object]]] = {
    "fields": read_fields,
    "restore": lambda host, session: restore_fields(host, session, []),
    "load": read_load,
    "photo": photograph,
}


_EVALUATED: dict[str, object] = {
    "fields": [],
    "restore": 0,
    "load": {"url": "u", "error_code": "", "status": 200},
    "photo": None,
}


#: Those that read by script, over any session on the page.
_SCRIPT_READS = [read for read in _READS if read != "photo"]


@pytest.mark.parametrize("read", _SCRIPT_READS)
async def test_every_read_runs_on_the_session_s_own_page(read: str) -> None:
    engine = _engine({"result": {"value": _EVALUATED[read]}})
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 0, "pageY": 0, "clientWidth": 10, "clientHeight": 10}
    }
    engine.responses["Page.captureScreenshot"] = {"data": ""}

    await _READS[read](make_host(mux=engine), make_session(mux=engine))

    assert {s for m, _, s in engine.calls if m != "Target.getTargets"} == {"host-page"}


_SENDS = [
    ("fields", "Runtime.evaluate"),
    ("restore", "Runtime.evaluate"),
    ("load", "Runtime.evaluate"),
    ("photo", "Page.getLayoutMetrics"),
    ("photo", "Page.captureScreenshot"),
]


@pytest.mark.parametrize(("read", "wedged"), _SENDS)
async def test_a_wedged_engine_fails_every_read_at_the_read_timeout(
    read: str, wedged: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_reads, "_READ_TIMEOUT_SECONDS", 0.01)
    engine = _engine()
    engine.responses["Page.getLayoutMetrics"] = {
        "cssVisualViewport": {"pageX": 0, "pageY": 0, "clientWidth": 10, "clientHeight": 10}
    }
    engine.hang_on = wedged

    with pytest.raises(CDPTimeoutError, match=wedged):
        await _READS[read](make_host(mux=engine), make_session(mux=engine))


@pytest.mark.parametrize("wedged", ["Target.attachToTarget", "Target.detachFromTarget"])
@pytest.mark.parametrize("read", _SCRIPT_READS)
async def test_a_read_of_another_focused_page_is_bounded_by_the_read_timeout(
    read: str, wedged: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(page_reads, "_READ_TIMEOUT_SECONDS", 0.01)
    engine = _engine({"result": {"value": None}})
    engine.responses["Target.getTargets"] = {
        "targetInfos": [
            {"targetId": t, "type": "page", "browserContextId": "ctx1"} for t in ("t1", "t2")
        ]
    }
    engine.hang_on = wedged
    session = make_session(mux=engine)
    session.focused_target_id = "t2"

    with pytest.raises(CDPTimeoutError, match=wedged):
        await _READS[read](make_host(mux=engine), session)

    assert wedged in engine.methods
