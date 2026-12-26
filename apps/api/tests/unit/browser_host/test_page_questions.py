"""A page's open dialog: heard by the host's own session, answered once, and only the one meant."""

from __future__ import annotations

import asyncio
from typing import Any, cast

import pytest

from app.browser_host import page_questions
from app.browser_host.cdp_mux import CdpCommandError, CdpMux, CDPTimeoutError
from app.browser_host.page_questions import PageQuestions
from tests.helpers import present
from tests.unit.browser_host.conftest import FakeMux

pytestmark = pytest.mark.unit

_ANSWER = "Page.handleJavaScriptDialog"


def _opens(session: str, message: str = "Sure?") -> dict[str, Any]:
    dialog = {"type": "confirm", "message": message, "url": "https://shop.test/"}
    return {"method": "Page.javascriptDialogOpening", "sessionId": session, "params": dialog}


def _closes(session: str) -> dict[str, Any]:
    return {"method": "Page.javascriptDialogClosed", "sessionId": session, "params": {}}


async def _watched() -> tuple[FakeMux, PageQuestions, str]:
    mux = FakeMux()
    questions = PageQuestions(cast(CdpMux, mux))
    return mux, questions, await questions.watch("t1")


async def test_a_page_is_watched_once_on_a_session_that_hears_its_dialogs() -> None:
    mux, questions, session = await _watched()

    assert await questions.watch("t1") == session

    assert mux.methods == ["Target.attachToTarget", "Page.enable"]
    assert mux.calls[-1][2] == session


async def test_a_question_waits_until_the_answer_meant_for_it() -> None:
    mux, questions, session = await _watched()
    mux.emit(_opens(session, "First?"))
    first = present(questions.on("t1"))
    mux.emit(_closes(session), _opens(session, "Second?"))
    second = present(questions.on("t1"))

    await questions.answer("t1", first.number, accept=True, text="")
    assert _ANSWER not in mux.methods
    await questions.answer("t1", second.number, accept=True, text="Ada")

    assert mux.calls[-1] == (_ANSWER, {"accept": True, "promptText": "Ada"}, session)
    assert (first.dialog.message, second.dialog.message) == ("First?", "Second?")
    assert (first.number, second.number) == (1, 2)


async def test_an_answer_the_page_no_longer_waits_for_closes_the_question() -> None:
    mux, questions, session = await _watched()
    mux.emit(_opens(session))
    mux.send_error = CdpCommandError({"message": "No dialog is showing"})

    await questions.answer("t1", present(questions.on("t1")).number, accept=False, text="")

    assert questions.on("t1") is None


async def test_a_page_that_closes_takes_its_question_with_it_and_is_watched_afresh() -> None:
    mux, questions, session = await _watched()
    mux.emit(_opens(session))
    answered = asyncio.ensure_future(questions.until_answered("t1"))
    await asyncio.sleep(0)

    gone = {"method": "Target.detachedFromTarget", "params": {"sessionId": session}}
    mux.emit(gone)
    assert questions.on("t1") is None
    # Heard twice, and after its dialog closed, it is still only gone.
    mux.emit(gone, _closes(session))

    await asyncio.wait_for(answered, 1)
    assert await questions.watch("t1") != session


async def test_waiting_for_a_question_ends_when_that_page_asks_and_not_another() -> None:
    mux, questions, session = await _watched()
    other = await questions.watch("t2")
    asked = asyncio.ensure_future(questions.until_asked("t1"))

    mux.emit(_opens(other))
    await asyncio.sleep(0)
    assert not asked.done()
    mux.emit(_opens(session))

    await asyncio.wait_for(asked, 1)


async def test_dismissing_answers_every_open_question_no(monkeypatch: pytest.MonkeyPatch) -> None:
    mux, questions, session = await _watched()
    other = await questions.watch("t2")
    mux.emit(_opens(session), _opens(other))
    send = mux.send_raw

    async def _closes_it(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await send(method, params, session_id)
        if method == _ANSWER:
            mux.emit(_closes(session_id))
        return reply

    monkeypatch.setattr(mux, "send_raw", _closes_it)
    await asyncio.wait_for(questions.dismiss(), 1)

    assert [(p, s) for m, p, s in mux.calls if m == _ANSWER] == [
        ({"accept": False, "promptText": ""}, session),
        ({"accept": False, "promptText": ""}, other),
    ]


async def test_dismissing_waits_until_the_page_has_let_its_question_go() -> None:
    mux, questions, session = await _watched()
    mux.emit(_opens(session))
    dismissing = asyncio.ensure_future(questions.dismiss())
    for _ in range(5):
        await asyncio.sleep(0)
    assert _ANSWER in mux.methods
    assert not dismissing.done()

    mux.emit(_closes(session))

    await asyncio.wait_for(dismissing, 1)


async def test_a_page_that_never_answers_its_watch_fails_inside_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(page_questions, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)
    mux = FakeMux(hang_on="Target.attachToTarget")

    with pytest.raises(CDPTimeoutError):
        await asyncio.wait_for(PageQuestions(cast(CdpMux, mux)).watch("t1"), 1)
