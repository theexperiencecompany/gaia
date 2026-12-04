"""Bounded CDP calls on one page session, and the one way a script is evaluated in a page.

Every call answers within BROWSER_CDP_TIMEOUT_SECONDS or raises PageUnresponsive;
a call the browser refuses raises TabUnavailable. A script that threw raises
PageScriptError (EngineScriptError when the engine lacks what it called), and a
document that went away under the call raises DocumentReplaced.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

from browser_use.browser.session import CDPSession
from cdp_use.cdp.runtime.commands import EvaluateReturns
from cdp_use.cdp.runtime.types import ExceptionDetails, RemoteObject

from app.constants.browser import BROWSER_CDP_TIMEOUT_SECONDS
from app.constants.log_tags import LogTag
from app.services.browser.exceptions import BrowserAutomationError
from shared.py.wide_events import log

_T = TypeVar("_T")

#: What a script throws where the engine lacks a DOM feature it calls (a missing
#: method is a TypeError, a missing global a ReferenceError), whatever the page is.
_ENGINE_GAP_ERRORS = frozenset({"TypeError", "ReferenceError"})
#: The smallest expression a tab that still answers evaluates.
_PROBE = "0"


class StalePage(BrowserAutomationError):
    """The decision no longer refers to the observed page; nothing was executed."""


class DocumentReplaced(StalePage):
    """The document went away under a call (a navigation committed): nothing ran in the next one."""


class PageUnresponsive(BrowserAutomationError):
    """A CDP call got no answer in time; whether an input it carried took effect is unknown."""


class TabUnavailable(BrowserAutomationError):
    """The browser refused a call on the tab or no longer has it (closed, crashed, focus lost)."""


class PageScriptError(BrowserAutomationError):
    """A script threw in a document that stayed: a real script error, not a navigation."""


class EngineScriptError(PageScriptError):
    """A script called a feature this browser engine does not have."""


def _refused(exc: RuntimeError) -> bool:
    """Whether exc is the browser's own answer refusing a call: cdp_use raises it with the error object."""
    return bool(exc.args) and isinstance(exc.args[0], dict)


async def bounded(call: Awaitable[_T], what: str) -> _T:
    """Await one CDP call: PageUnresponsive when it gets no answer in time, TabUnavailable when refused."""
    try:
        return await asyncio.wait_for(call, timeout=BROWSER_CDP_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        log.warning(f"{LogTag.BROWSER} CDP call got no answer", call=what)
        raise PageUnresponsive(
            f"{what} got no answer in {BROWSER_CDP_TIMEOUT_SECONDS:.0f}s"
        ) from exc
    except RuntimeError as exc:
        if not _refused(exc):
            raise
        raise TabUnavailable(f"{what} was refused: {exc.args[0]}") from exc


async def _run(session: CDPSession, expression: str) -> EvaluateReturns:
    return await bounded(
        session.cdp_client.send.Runtime.evaluate(
            params={"expression": expression, "returnByValue": True, "awaitPromise": True},
            session_id=session.session_id,
        ),
        "Runtime.evaluate",
    )


async def evaluate(session: CDPSession, expression: str) -> object:
    """Return what expression evaluates to in the session's page, by value and a promise awaited.

    Every expression this adapter evaluates returns a value, so an undefined result,
    or a call the browser cut off while the tab still answers, is the document
    going away under it (DocumentReplaced).
    """
    try:
        response: EvaluateReturns = await _run(session, expression)
    except TabUnavailable:
        # Refused by a navigation that committed mid-call, or by a tab that is gone:
        # only a tab that answers the next call is still there.
        await _run(session, _PROBE)
        raise DocumentReplaced from None
    details: ExceptionDetails | None = response.get("exceptionDetails")
    if details is not None:
        exception: RemoteObject | None = details.get("exception")
        thrown = (exception.get("description") if exception else None) or details["text"]
        if exception is not None and exception.get("className") in _ENGINE_GAP_ERRORS:
            raise EngineScriptError(f"A page script failed: {thrown}")
        raise PageScriptError(f"A page script failed: {thrown}")
    result: RemoteObject = response["result"]
    if result["type"] == "undefined":
        raise DocumentReplaced
    return result.get("value")
