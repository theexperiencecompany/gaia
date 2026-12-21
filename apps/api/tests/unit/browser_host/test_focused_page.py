"""Which page a trusted host read opens: the session's own, or the one the user brought forward."""

from __future__ import annotations

import pytest

from app.browser_host.cdp_mux import CDPTimeoutError
from app.browser_host.focused_page import focused_page
from tests.unit.browser_host.conftest import FakeMux, make_host, make_session

pytestmark = pytest.mark.unit


def _pages(*target_ids: str) -> dict[str, list[dict[str, str]]]:
    return {
        "targetInfos": [
            {"targetId": t, "type": "page", "browserContextId": "ctx1"} for t in target_ids
        ]
    }


async def test_the_session_s_own_page_is_read_on_its_own_cdp_session() -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages("t1")})

    async with focused_page(make_host(mux=engine), make_session(mux=engine), timeout=1) as page:
        assert page == "host-page"

    assert engine.attached == []


async def test_a_page_with_no_open_page_falls_back_to_the_session_s_own() -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages()})

    async with focused_page(make_host(mux=engine), make_session(mux=engine), timeout=1) as page:
        assert page == "host-page"


async def test_another_focused_page_is_attached_for_the_read_and_detached_after() -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages("t1", "t2")})
    session = make_session(mux=engine)
    session.focused_target_id = "t2"

    async with focused_page(make_host(mux=engine), session, timeout=1) as page:
        assert page == engine.attached[0]
        assert engine.params_for("Target.attachToTarget") == [{"targetId": "t2", "flatten": True}]
        assert engine.detached == []

    assert engine.detached == [page]


async def test_the_attached_page_is_detached_even_when_the_read_fails() -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages("t1", "t2")})
    session = make_session(mux=engine)
    session.focused_target_id = "t2"

    with pytest.raises(RuntimeError, match="read failed"):
        async with focused_page(make_host(mux=engine), session, timeout=1):
            raise RuntimeError("read failed")

    assert engine.detached == engine.attached


async def test_events_the_attached_page_sends_during_the_read_are_dropped() -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages("t1", "t2")})
    session = make_session(mux=engine)
    session.focused_target_id = "t2"

    async with focused_page(make_host(mux=engine), session, timeout=1) as page:
        engine.emit({"method": "Page.frameNavigated", "sessionId": page, "params": {}})

    assert engine.detached == [page]


@pytest.mark.parametrize("wedged", ["Target.attachToTarget", "Target.detachFromTarget"])
async def test_an_engine_that_stops_answering_fails_the_read_at_its_timeout(wedged: str) -> None:
    engine = FakeMux(responses={"Target.getTargets": _pages("t1", "t2")}, hang_on=wedged)
    session = make_session(mux=engine)
    session.focused_target_id = "t2"

    with pytest.raises(CDPTimeoutError, match=wedged):
        async with focused_page(make_host(mux=engine), session, timeout=0.01):
            pass
