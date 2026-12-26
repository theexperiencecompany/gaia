"""GAIA typing a secret: only into a focused field that is https on the secret's site."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import pytest

from app.browser_host import typing as typing_mod, typing as typing_module
from app.browser_host.cdp_mux import CDPTimeoutError
from app.browser_host.elements import PAGE_ELEMENT
from app.browser_host.gate_records import SecretDocument
from app.browser_host.page_inspector import FOCUSED_ELEMENT_SCRIPT
from app.browser_host.typing import NOT_A_SECRET_FIELD, FieldNotOnSiteError, type_into_focus
from tests.browser_factories import element
from tests.unit.browser_host.conftest import FakeMux, make_host, make_session

pytestmark = pytest.mark.unit

_OWN_PAGE = {"targetInfos": [{"targetId": "t1", "type": "page", "browserContextId": "ctx1"}]}
_FRAME_TREE = {"frameTree": {"frame": {"id": "frame-1", "loaderId": "loader-1"}}}


def _field(document_url: str) -> dict[str, Any]:
    password = element("Password", input_type="password", document_url=document_url)
    return PAGE_ELEMENT.dump_python(password, mode="json")


def _engine(focused: dict[str, Any] | None) -> FakeMux:
    engine = FakeMux(
        responses={
            "Target.getTargets": _OWN_PAGE,
            "DOM.describeNode": {"node": {"backendNodeId": 3}},
            "Page.getFrameTree": _FRAME_TREE,
        }
    )
    engine.responses["Runtime.evaluate"] = {"result": {"objectId": "f"} if focused else {}}
    engine.responses["Runtime.callFunctionOn"] = {"result": {"value": focused}}
    return engine


async def test_a_secret_is_typed_into_a_field_on_its_site_and_remembered() -> None:
    engine = _engine(_field("https://accounts.github.com/login"))
    session = make_session(mux=engine)

    host = await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert host == "accounts.github.com"
    assert engine.params_for("Input.insertText") == [{"text": "hunter2"}]
    assert [s for m, _, s in engine.calls if m == "Input.insertText"] == ["host-page"]
    assert session.typed_secrets == {"hunter2"}
    assert session.secret_documents == {SecretDocument("frame-1", "loader-1")}


@pytest.mark.regression
async def test_a_secret_replaces_what_the_field_already_holds() -> None:
    """A second try typed the password after the first one, and the site refused both."""
    engine = _engine(_field("https://github.com/login"))

    await type_into_focus(make_host(mux=engine), make_session(mux=engine), "hunter2", "github.com")

    typed_at = engine.calls.index(("Input.insertText", {"text": "hunter2"}, "host-page"))
    assert engine.calls[typed_at - 1] == (
        "Runtime.evaluate",
        {"expression": f"{FOCUSED_ELEMENT_SCRIPT}.select()"},
        "host-page",
    )


@pytest.mark.parametrize(
    "document_url",
    [
        "http://github.com/login",
        "https://notgithub.com/login",
        "https://github.com.evil.test/login",
        "file:///login",
    ],
    ids=["plain-http", "lookalike", "suffix-host", "no-host"],
)
async def test_a_field_off_the_secret_s_site_is_never_typed_into(document_url: str) -> None:
    engine = _engine(_field(document_url))
    session = make_session(mux=engine)

    with pytest.raises(FieldNotOnSiteError, match="github.com"):
        await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert "Input.insertText" not in engine.methods
    assert session.typed_secrets == set()
    assert session.secret_documents == set()


@pytest.mark.parametrize(
    "field",
    [{"input_type": "text", "label": "Search"}, {"tag": "textarea", "input_type": ""}],
    ids=["text", "textarea"],
)
async def test_a_secret_is_never_typed_into_a_field_that_shows_it(field: dict[str, Any]) -> None:
    engine = _engine({**_field("https://github.com/search"), **field})
    session = make_session(mux=engine)

    with pytest.raises(
        typing_module.FieldNotForSecretError, match=f"^{re.escape(NOT_A_SECRET_FIELD)}$"
    ):
        await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert "Input.insertText" not in engine.methods
    assert session.typed_secrets == set()


async def test_a_one_time_code_field_takes_a_secret() -> None:
    engine = _engine(
        {**_field("https://github.com/2fa"), "input_type": "text", "autocomplete": "one-time-code"}
    )
    session = make_session(mux=engine)

    await type_into_focus(make_host(mux=engine), session, "123456", "github.com")

    assert engine.params_for("Input.insertText") == [{"text": "123456"}]


async def test_with_nothing_focused_nothing_is_typed() -> None:
    engine = _engine(None)
    session = make_session(mux=engine)

    with pytest.raises(FieldNotOnSiteError):
        await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert "Input.insertText" not in engine.methods


async def test_a_field_inside_a_cross_origin_frame_marks_both_documents_as_holding_it() -> None:
    engine = _engine(None)
    engine.queues["Runtime.evaluate"] = [
        {"result": {"objectId": "outer"}},
        {"result": {"objectId": "inner"}},
    ]
    engine.queues["DOM.describeNode"] = [
        {"node": {"backendNodeId": 7}},
        {"node": {"backendNodeId": 7, "frameId": "login-frame"}},
        {"node": {"backendNodeId": 8}},
    ]
    engine.queues["Runtime.callFunctionOn"] = [
        {"result": {"value": {**_field("https://github.com/"), "tag": "iframe"}}},
        {"result": {"value": _field("https://github.com/login")}},
    ]
    engine.queues["Page.getFrameTree"] = [
        _FRAME_TREE,
        {"frameTree": {"frame": {"id": "frame-2", "loaderId": "loader-2"}}},
    ]
    session = make_session(mux=engine)

    await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert [s for m, _, s in engine.calls if m == "Page.getFrameTree"] == [
        "host-page",
        engine.attached[0],
    ]
    assert session.secret_documents == {
        SecretDocument("frame-1", "loader-1"),
        SecretDocument("frame-2", "loader-2"),
    }


@pytest.mark.parametrize("wedged", ["Input.insertText", "Target.attachToTarget"])
async def test_an_engine_that_stops_answering_fails_the_typing_at_its_timeout(
    wedged: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(typing_mod, "_TYPING_TIMEOUT_SECONDS", 0.01)
    engine = _engine(_field("https://github.com/login"))
    engine.responses["Target.getTargets"] = {
        "targetInfos": [
            {"targetId": t, "type": "page", "browserContextId": "ctx1"} for t in ("t1", "t2")
        ]
    }
    engine.hang_on = wedged
    session = make_session(mux=engine)
    monkeypatch.setattr(
        session, "focused_target_id", "t2" if wedged == "Target.attachToTarget" else None
    )

    with pytest.raises(CDPTimeoutError, match=wedged):
        async with asyncio.timeout(1):
            await type_into_focus(make_host(mux=engine), session, "hunter2", "github.com")

    assert session.typed_secrets == set()


async def test_an_engine_that_stops_answering_while_the_field_is_cleared_fails_at_the_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(typing_mod, "_TYPING_TIMEOUT_SECONDS", 0.01)
    engine = _engine(_field("https://github.com/login"))
    answer = engine.send_raw

    async def send_raw(
        method: str, params: dict[str, Any] | None = None, *, session_id: str | None = None
    ) -> dict[str, Any]:
        if params == {"expression": f"{FOCUSED_ELEMENT_SCRIPT}.select()"}:
            await asyncio.Event().wait()
        return await answer(method, params, session_id=session_id)

    monkeypatch.setattr(engine, "send_raw", send_raw)

    with pytest.raises(CDPTimeoutError, match=r"Runtime\.evaluate"):
        async with asyncio.timeout(1):
            await type_into_focus(
                make_host(mux=engine), make_session(mux=engine), "hunter2", "github.com"
            )

    assert "Input.insertText" not in engine.methods
