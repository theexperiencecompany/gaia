"""Holds the requests a press causes until GAIA knows whether they commit anything.

The words on a button say little ("Apply" filters a list or sends an application); what the
press sends says more. A request a press of GAIA's caused that could change
something on a site waits here, and GAIA, which watches this list, judges it at once with the
control and the page. A press answers for what is sent until the next press, typing or page. A harmless one is released. A final one is dropped and the user asked:
once they approve, the repeated press sends it. Nothing sent means nothing to judge.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field, replace
import json
import re
import time
from urllib.parse import parse_qsl, urlsplit

from app.browser_host.cdp_mux import CdpCommandError, CdpFrame, CdpMux
from app.browser_host.gate_records import GateRecord, Held, PermitAction, PermitKey, Refusal
from app.browser_host.sandbox_wire import RefusalKind
from app.constants.browser import CONTROL_SENDS
from app.utils.background_tasks import spawn_background_task

REQUEST_PAUSED = "Fetch.requestPaused"
#: The methods that read: they never wait.
READS = frozenset({"GET", "HEAD", "OPTIONS"})
_DOCUMENT = "Document"
#: What a page asks a site for; a picture or a script is never a step.
_ASKS = frozenset({_DOCUMENT, "XHR", "Fetch"})
#: How long after a press a request may take to start before the press counts as having sent nothing.
_STARTS_WITHIN_SECONDS = 0.15
#: How long a press waits on the verdicts of what it sent before it is refused as unread.
_JUDGED_WITHIN_SECONDS = 30.0
#: A request no one asked about for this long is dropped: a site has given up on it by then.
_HELD_AT_MOST_SECONDS = 40.0
_POLL_SECONDS = 0.02
_BODY_SHOWN_CHARS = 400
_URL_SHOWN_CHARS = 200
_VALUE_SHOWN_CHARS = 60
_SECRET_NAME = re.compile(
    r"pass(?:word|wd|code)?|secret|token|otp|cvv|cvc|csrf|\bpin\b", re.IGNORECASE
)
_VARIES = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d+|[0-9a-f]{16,}", re.IGNORECASE)


@dataclass(slots=True)
class Press:
    """The press a request is put down to."""

    page: str
    url: str
    #: The control, described for the judge.
    control: dict[str, object]
    summary: str
    #: The control's words name a final step, so even what only reads is looked at: some sites commit on a GET.
    suspect: bool = False
    at: float = field(default_factory=time.monotonic)
    #: The user approved what it sends: the rest of its requests go too.
    approved: bool = False
    #: The refusal of the first request judged final, until the cell is told.
    stopped: Refusal | None = None


@dataclass(frozen=True, slots=True)
class _Request:
    """One paused request."""

    request_id: str
    press: Press
    shown: str
    #: What it is, whatever its values; None when its body cannot be read.
    signature: str | None
    #: What it is, its words included: the one a harmless verdict stands for.
    exact: str | None
    #: Its place among every request the session ever held.
    place: int = 0


def _fields(body: str) -> object | None:
    """Return a request body as its fields; None when it is neither JSON nor a form."""
    try:
        return json.loads(body)
    except ValueError:
        pairs = parse_qsl(body, keep_blank_values=True)
        return dict(pairs) if pairs and body.isprintable() else None


def _shown(value: object, name: str = "") -> object:
    """Return a body with its secrets out and its long values cut."""
    if isinstance(value, dict):
        return {key: _shown(inner, str(key)) for key, inner in value.items()}
    if isinstance(value, list):
        return [_shown(inner, name) for inner in value[:5]]
    if _SECRET_NAME.search(name):
        return "[hidden]"
    return value[:_VALUE_SHOWN_CHARS] if isinstance(value, str) else value


def _exact(url: str, fields: object | None) -> str:
    """Name a request with its words, numbers and ids aside: one address may serve every step of a site."""
    parts = urlsplit(url)
    words = json.dumps([parts.netloc, parts.path, parse_qsl(parts.query), fields], sort_keys=True)
    return _VARIES.sub("*", words)


def _signature(method: str, url: str, fields: object | None) -> str:
    """Name a request by its address and its fields' names, not their values."""
    parts = urlsplit(url)
    bodies = fields if isinstance(fields, list) else [fields]
    named = [
        [str(body.get("operationName", "")), *sorted(map(str, body))]
        for body in bodies
        if isinstance(body, dict)
    ]
    query = sorted(name for name, _ in parse_qsl(parts.query, keep_blank_values=True))
    return json.dumps(
        [method, parts.hostname, _VARIES.sub("*", parts.path), query, named], separators=(",", ":")
    )


class HeldSends:
    """One session's paused requests, and the press each is put down to; mux is the engine's root connection."""

    def __init__(self, mux: CdpMux, record: GateRecord, secrets: set[str]) -> None:
        self._mux = mux
        self._record = record
        self._secrets = secrets
        self._press: Press | None = None
        #: What waits, by the refusal GAIA judges it under.
        self._waiting: dict[str, _Request] = {}
        #: How many were ever held: each one's place, so a watcher says how far it has read.
        self._count = 0
        self._news = asyncio.Event()
        #: What pages send unprompted, and what a control was judged to send harmlessly.
        self._unprompted: set[str] = set()
        self._cleared: set[tuple[str, str]] = set()
        #: The presses judged final that the cell has not been told of.
        self._stopped: list[Press] = []

    @property
    def press(self) -> Press | None:
        """The press a request made now is put down to; None when it is the page's own."""
        return self._press

    def pressed(self, press: Press) -> None:
        """Put what is sent from now on down to this press."""
        self._press = press

    def answered(self, page: str, url: str, question: str) -> None:
        """Note the page's question GAIA answers OK, part of the press that raised it."""
        if self._press is None:
            summary = f'Answer OK to the page\'s question "{question}"'
            self._press = Press(page, url, {}, summary)
        self._press.control["page_asked"] = question
        self._press.at = time.monotonic()

    def commits_nothing(self) -> None:
        """Put what is sent from now on down to no press: GAIA typed, or ran code already judged."""
        self._press = None

    def take(self, params: CdpFrame, press: Press | None) -> None:
        """Release, hold or drop a paused request of this session, made after press."""
        request = params["request"]
        method, kind = request["method"], params["resourceType"]
        looked_at = press is not None and press.suspect and kind in _ASKS and not press.approved
        if method in READS and not (looked_at and self._leads_somewhere(press, request["url"])):
            if kind == _DOCUMENT and press is not None and params["frameId"] == press.page:
                # The page moved on: what the next one loads is not the press's.
                self._press = None if self._press is press else self._press
            self._release(params["requestId"])
            return
        body = request.get("postData", "")
        fields = _fields(body) if body else {}
        unread = fields is None or bool(request.get("hasPostData") and not body)
        signature = None if unread else _signature(method, request["url"], fields)
        exact = None if unread else _exact(request["url"], fields)
        if press is None and exact is not None:
            self._unprompted.add(exact)
        if press is None or self._may_go(press, signature, exact):
            self._release(params["requestId"])
            return
        text = _unread_body(body) if unread else self._text(fields)
        shown = f"{method} {request['url'][:_URL_SHOWN_CHARS]}\n{text}"
        held = _Request(params["requestId"], press, shown, signature, exact)
        if press.stopped is not None:
            self._drop(held)
            return
        self._hold(held)

    def _hold(self, request: _Request) -> None:
        """Keep a request waiting under a refusal of its own, for GAIA to judge."""
        press = request.press
        control = json.dumps({**press.control, CONTROL_SENDS: request.shown}, ensure_ascii=False)
        subject = json.dumps([request.signature or press.summary])
        refusal = self._record.refuse(
            RefusalKind.NEEDS_CHECK,
            press.summary,
            url=press.url,
            held=Held(control=control),
            permit=PermitKey(press.page, PermitAction.SEND, subject),
        )
        self._count += 1
        self._waiting[refusal.refusal_id] = replace(request, place=self._count)
        self._news.set()
        loop = asyncio.get_running_loop()
        loop.call_later(_HELD_AT_MOST_SECONDS, self._expire, refusal.refusal_id)

    async def after(self, place: int, within: float) -> tuple[list[str], int]:
        """Return the refusals that wait past place, and the place now; waits for one, empty when none comes.

        Reading takes nothing: a watcher whose cell ended leaves every one to the next.
        """
        if self._count <= place:
            self._news.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._news.wait(), within)
        waiting = [i for i, request in self._waiting.items() if request.place > place]
        return waiting, self._count

    def end(self) -> None:
        """Put what is sent from now on down to no press, and drop what still waits: GAIA stopped driving."""
        self._press = None
        for refusal_id in tuple(self._waiting):
            self._expire(refusal_id)

    def _text(self, fields: object) -> str:
        text = json.dumps(_shown(fields), ensure_ascii=False)
        for secret in self._secrets:
            text = text.replace(secret, "[hidden]")
        return text[:_BODY_SHOWN_CHARS]

    def _leads_somewhere(self, press: Press | None, url: str) -> bool:
        """Whether a read is one the pressed page never made before the press."""
        return press is not None and _exact(url, {}) not in self._unprompted

    def _may_go(self, press: Press, signature: str | None, exact: str | None) -> bool:
        if press.approved:
            return True
        if exact in self._unprompted or (_control_key(press), exact) in self._cleared:
            return True
        return self._approve(press, signature or press.summary)

    def _approve(self, press: Press, subject: str) -> bool:
        """Spend the user's approval of what this press sends, if there is one."""
        for key in tuple(self._record.permits):
            if key.action is not PermitAction.SEND or key.page != press.page:
                continue
            if subject in json.loads(key.subject) and self._record.take(key):
                press.approved = True
        return press.approved

    def _release(self, request_id: str) -> None:
        spawn_background_task(self._tell("Fetch.continueRequest", {"requestId": request_id}))

    def _drop(self, request: _Request) -> None:
        params = {"requestId": request.request_id, "errorReason": "Aborted"}
        spawn_background_task(self._tell("Fetch.failRequest", params))

    async def _tell(self, method: str, params: CdpFrame) -> None:
        try:
            await self._mux.send_raw(method, params)
        except CdpCommandError:
            # The page gave up on the request first: there is nothing left to release or drop.
            return

    def _expire(self, refusal_id: str) -> None:
        request = self._waiting.pop(refusal_id, None)
        if request is not None:
            self._drop(request)

    def permitted(self, refusal_id: str) -> None:
        """Release a request judged harmless; the same one from the same control goes through from now."""
        request = self._waiting.pop(refusal_id, None)
        if request is None:
            return
        key = self._record.refusals[refusal_id].permit
        if key is not None:
            self._record.take(key)
        if request.exact is not None:
            self._cleared.add((_control_key(request.press), request.exact))
        self._release(request.request_id)

    def judged_final(self, refusal: Refusal) -> None:
        """Drop everything a final press still sends: the user is asked, and the approved press sends it anew."""
        request = self._waiting.pop(refusal.refusal_id, None)
        if request is None:
            return
        request.press.stopped = request.press.stopped or refusal
        self._stopped.append(request.press)
        self._drop(request)
        for other_id, other in tuple(self._waiting.items()):
            if other.press is request.press:
                self._expire(other_id)

    async def settle(self, *, wait: bool) -> Refusal | None:
        """Return the refusal of a press judged final, if any; with wait, once what was sent is judged."""
        deadline = time.monotonic() + _JUDGED_WITHIN_SECONDS
        while True:
            if self._stopped:
                stopped = self._stopped.pop(0).stopped
                self._stopped.clear()
                return stopped
            press = self._press
            starting = press is not None and time.monotonic() - press.at < _STARTS_WITHIN_SECONDS
            if not wait or not (self._waiting or starting):
                return None
            if time.monotonic() >= deadline:
                summary = next(iter(self._waiting.values())).press.summary if self._waiting else ""
                self.end()
                return self._record.refuse(
                    RefusalKind.FORBIDDEN,
                    f"{summary}: what it sends could not be checked in time; try again",
                )
            await asyncio.sleep(_POLL_SECONDS)


def _unread_body(body: str) -> str:
    """Say a body is not fields, with its text when it is text."""
    return (
        f"[unreadable body] {body[:_BODY_SHOWN_CHARS]}" if _is_text(body) else "[unreadable body]"
    )


def _is_text(body: str) -> bool:
    return all(char.isprintable() or char.isspace() for char in body[:_BODY_SHOWN_CHARS])


def _control_key(press: Press) -> str:
    """Name a control by its page and label, for what it was judged to send."""
    parts = urlsplit(press.url)
    return f"{parts.hostname}{_VARIES.sub('*', parts.path)} {press.summary}"
