"""The final-step gate on the sandbox's CDP connection: decides each gated command from the page.

cdp_policy.py says which commands are gated; this reads the page through the client's
own CDP session (the mux routes these replies to the host, never to the client) and
decides with irreversible.py and user_only.py. A stopped command is kept in the
session's GateRecord and answered with a CDP error naming the refusal's id, which the
sandbox relays to the API; a permit the API armed for that exact action lets it through
once. Anything the gate cannot read is refused: the gate fails closed.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
from typing import Any, NamedTuple

from pydantic import ValidationError

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
    cdp_attach,
    cdp_call,
    cdp_detach,
)
from app.browser_host.cdp_policy import (
    CALL_FUNCTION_METHOD,
    NAVIGATE_METHOD,
    CdpRule,
    rule_for,
)
from app.browser_host.gate_records import (
    GateRecord,
    PermitKey,
    Refusal,
    RefusalKind,
    SecretDocument,
    code_hash,
    dialog_permit,
)
from app.constants.browser import UserOnlyStep
from app.services.browser.elements import (
    ELEMENT_FACTS_FUNCTION,
    FIELD_FACTS_SCRIPT,
    PAGE_ELEMENT,
    PAGE_FIELDS,
    PageElement,
)
from app.services.browser.irreversible import (
    FRAME_TAGS,
    Gesture,
    accepted_terms,
    final_kind,
    label_kind,
)
from app.services.browser.user_only import typed_by_gaia_only, user_only_step

#: Held page JavaScript on a page with a password or one-time-code field: the user approves it.
JS_ON_TYPED_ONLY_PAGE = "Run page JavaScript on a page with a password or one-time-code field"
#: How long one of the gate's own reads may take; the engine is on this host.
_GATE_READ_TIMEOUT_SECONDS = 5.0
#: CDP's implementation-defined server-error code, used for a refused command.
CDP_REFUSED_CODE = -32000
#: What V8 says when a side-effect-free evaluation would have changed something.
_SIDE_EFFECT_ERROR = "EvalError: Possible side-effect in debug-evaluate"
#: The engine's answer when nothing is under the pointer: a press there reaches no element.
_NO_NODE_AT_LOCATION = "No node found at given location"
#: Frames inside frames the gate follows before it gives up and refuses.
_FRAME_DEPTH_LIMIT = 4
_PRESS_EVENTS = frozenset({"mousePressed"})
_TYPING_KEY_EVENTS = frozenset({"keyDown", "rawKeyDown", "char"})
_ENTER_KEYS = frozenset({"Enter", "NumpadEnter"})
_LINE_BREAKS = "\r\n"
_SPACE_KEYS = frozenset({" ", "Space", "Spacebar"})
#: Dialogs whose OK commits something; an alert's OK only closes it.
_COMMITTING_DIALOGS = frozenset({"confirm", "prompt", "beforeunload"})
_DIALOG_OPENING = "Page.javascriptDialogOpening"
_DIALOG_CLOSED = "Page.javascriptDialogClosed"
_ATTACHED = "Target.attachedToTarget"
#: A permit's action for page JavaScript on a page holding a secret: it stands until it lapses.
_SECRET_READ = "secret_read"  # nosec B105 -- a permit action name, not a credential
#: Why the gate held page JavaScript on a document holding a secret GAIA typed (the judge reads it).
SECRET_PAGE_READ = "Run page JavaScript on a page holding a password GAIA typed"  # nosec B105 -- a refusal summary, not a credential
#: The element a click lands on, climbed to the control that owns it (a span inside a button is the button);
#: null for the blank space of a container holding form controls, which a press reaches none of.
CLICKED_FACTS_FUNCTION = (
    "function() { const owner = this.closest && this.closest("
    "'button, a, input, select, textarea, summary, label, [role=button], [role=link], "
    "[role=checkbox], [role=switch], [role=radio], [role=menuitem], [role=option], [role=tab], "
    "[onclick]'); "
    "if (!owner && this.querySelector && this.querySelector('button, input, select, textarea')) "
    "return null; "
    f"return ({ELEMENT_FACTS_FUNCTION}).call(owner || this); }}"
)
#: The element with focus, down through open shadow roots and same-origin frames, as an object.
FOCUSED_ELEMENT_SCRIPT = """(() => {
  let e = document.activeElement;
  for (;;) {
    const inner = e && ((e.shadowRoot && e.shadowRoot.activeElement) ||
      (e.contentDocument && e.contentDocument.activeElement));
    if (!inner || inner === e) break;
    e = inner;
  }
  return !e || e === e.ownerDocument.body || e === e.ownerDocument.documentElement ? null : e;
})()"""


class GateUnreadable(RuntimeError):
    """Raised when the gate cannot read the page it must decide from."""


@dataclass(frozen=True, slots=True)
class Located:
    """An element the gate read: its backendNodeId (what a permit names) and its facts."""

    backend_node_id: int
    element: PageElement
    #: The CDP session it was read on: the frame's own when it sits in a cross-origin frame.
    cdp_session: str


def refusal_reply(message_id: int | None, reason: str, refusal: Refusal | None = None) -> CdpFrame:
    """Build the CDP error a refused command gets; data carries the refusal for the sandbox to relay."""
    error: dict[str, Any] = {"code": CDP_REFUSED_CODE, "message": reason}
    if refusal is not None:
        error["data"] = json.dumps(
            {
                "gaia_refusal": refusal.refusal_id,
                "kind": refusal.kind.value,
                "summary": refusal.summary,
            }
        )
    return {"id": message_id, "error": error}


def _params(message: CdpFrame) -> dict[str, Any]:
    params = message.get("params")
    return params if isinstance(params, dict) else {}


def _session_of(message: CdpFrame) -> str:
    session = message.get("sessionId")
    return session if isinstance(session, str) else ""


def _code_of(message: CdpFrame) -> str:
    """Return the JavaScript a command runs; a function call names the object and arguments it runs on."""
    params = _params(message)
    if message.get("method") != CALL_FUNCTION_METHOD:
        code = params.get("expression")
        return code if isinstance(code, str) else ""
    declaration = params.get("functionDeclaration")
    binding = json.dumps([params.get("objectId"), params.get("arguments")])
    return f"({declaration if isinstance(declaration, str) else ''}).apply(...{binding})"


def _key_gestures(params: dict[str, Any]) -> tuple[Gesture, ...]:
    key = params.get("key")
    text = params.get("text")
    # Any line break in the text is an Enter to the engine, wherever it sits ("a\r", "\r\r").
    if key in _ENTER_KEYS or (isinstance(text, str) and any(c in text for c in _LINE_BREAKS)):
        return (Gesture.ENTER,)
    if key in _SPACE_KEYS or text == " ":
        return (Gesture.CLICK,)
    return ()


def _types_text(params: dict[str, Any]) -> bool:
    text = params.get("text")
    return isinstance(text, str) and bool(text) and text.isprintable()


def is_side_effect_reply(reply: CdpFrame) -> bool:
    """Whether an evaluation's reply is V8 refusing it for a side effect."""
    result = reply.get("result")
    remote = result.get("result") if isinstance(result, dict) else None
    description = remote.get("description") if isinstance(remote, dict) else None
    return isinstance(description, str) and description.startswith(_SIDE_EFFECT_ERROR)


def _discard(_frame: CdpFrame) -> None:
    """Swallow the events of a frame session the gate attached only to read."""


class PageInspector:
    """Reads the page a command would act on, through the client's own CDP session.

    A cross-origin frame is another target: the gate attaches to it itself and reads the
    element inside, so a click or a key aimed into a payment or sign-in frame is decided
    on what it reaches, never on the frame that wraps it.
    """

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        # frame id -> the gate's own CDP session on that frame's target.
        self._frames: dict[str, str] = {}

    async def close(self) -> None:
        """Detach every frame session the gate opened."""
        frames, self._frames = self._frames, {}
        for session in frames.values():
            try:
                await cdp_detach(self._mux, session, timeout=_GATE_READ_TIMEOUT_SECONDS)
            except (CdpCommandError, CDPTimeoutError):
                continue

    async def _call(self, method: str, params: CdpFrame, session: str) -> CdpFrame:
        return await cdp_call(
            self._mux,
            method,
            params,
            session_id=session or None,
            timeout=_GATE_READ_TIMEOUT_SECONDS,
        )

    async def _facts_of(self, object_id: str, function: str, session: str) -> PageElement | None:
        reply = await self._call(
            CALL_FUNCTION_METHOD,
            {"functionDeclaration": function, "objectId": object_id, "returnByValue": True},
            session,
        )
        return PAGE_ELEMENT.validate_python(reply["result"].get("value"))

    async def _inner_session(self, session: str, backend_node_id: int) -> str:
        """Return the gate's session on the cross-origin frame a frame element holds."""
        node = await self._call("DOM.describeNode", {"backendNodeId": backend_node_id}, session)
        frame_id = node["node"].get("frameId")
        if not isinstance(frame_id, str):
            raise GateUnreadable("a frame element named no frame")
        if frame_id not in self._frames:
            self._frames[frame_id] = await cdp_attach(
                self._mux, frame_id, _discard, timeout=_GATE_READ_TIMEOUT_SECONDS
            )
        return self._frames[frame_id]

    async def _hit(self, session: str, x: float, y: float) -> Located | None:
        try:
            hit = await self._call(
                "DOM.getNodeForLocation",
                {"x": int(x), "y": int(y), "includeUserAgentShadowDOM": True},
                session,
            )
        except CdpCommandError as exc:
            if _NO_NODE_AT_LOCATION in str(exc):
                return None
            raise
        backend = hit.get("backendNodeId")
        if not isinstance(backend, int):
            return None
        resolved = await self._call("DOM.resolveNode", {"backendNodeId": backend}, session)
        facts = await self._facts_of(
            resolved["object"]["objectId"], CLICKED_FACTS_FUNCTION, session
        )
        return Located(backend, facts, session) if facts is not None else None

    async def element_at(self, session: str, x: float, y: float) -> Located | None:
        """Return the control a press at (x, y) reaches, inside any cross-origin frame; None for no element."""
        for _ in range(_FRAME_DEPTH_LIMIT):
            located = await self._hit(session, x, y)
            if located is None or located.element.tag not in FRAME_TAGS:
                return located
            box = await self._call(
                "DOM.getBoxModel", {"backendNodeId": located.backend_node_id}, session
            )
            content = box["model"]["content"]
            session = await self._inner_session(session, located.backend_node_id)
            x, y = x - float(content[0]), y - float(content[1])
        raise GateUnreadable("frames nested too deep")

    async def _focused_here(self, session: str) -> Located | None:
        reply = await self._call(
            "Runtime.evaluate",
            {"expression": FOCUSED_ELEMENT_SCRIPT, "throwOnSideEffect": True},
            session,
        )
        object_id = reply["result"].get("objectId")
        if not isinstance(object_id, str):
            return None
        node = await self._call("DOM.describeNode", {"objectId": object_id}, session)
        facts = await self._facts_of(object_id, ELEMENT_FACTS_FUNCTION, session)
        return Located(node["node"]["backendNodeId"], facts, session) if facts is not None else None

    async def focused(self, session: str) -> Located | None:
        """Return the element with focus, inside any cross-origin frame; None when only the page has it."""
        for _ in range(_FRAME_DEPTH_LIMIT):
            located = await self._focused_here(session)
            if located is None or located.element.tag not in FRAME_TAGS:
                return located
            session = await self._inner_session(session, located.backend_node_id)
        raise GateUnreadable("frames nested too deep")

    async def document(self, session: str) -> SecretDocument:
        """Return the document the session drives, as CDP names it: a navigation makes a new one."""
        frame = (await self._call("Page.getFrameTree", {}, session))["frameTree"]["frame"]
        return SecretDocument(frame["id"], frame["loaderId"])

    async def typed_only_field(self, session: str) -> UserOnlyStep | None:
        """Return why only GAIA may type on the session's document (a password or code field); None without one."""
        reply = await self._call(
            "Runtime.evaluate",
            # The gate's own read: innerText lays the page out, which V8 counts as a side effect.
            {"expression": FIELD_FACTS_SCRIPT, "returnByValue": True},
            session,
        )
        fields = PAGE_FIELDS.validate_python(reply["result"].get("value"))
        return next((step for field in fields if (step := typed_by_gaia_only(field))), None)

    async def url(self, session: str) -> str:
        """Return the URL of the document the session drives."""
        reply = await self._call(
            "Runtime.evaluate",
            {"expression": "location.href", "returnByValue": True, "throwOnSideEffect": True},
            session,
        )
        value = reply["result"].get("value")
        return value if isinstance(value, str) else ""


class OpenDialog(NamedTuple):
    """A JavaScript dialog the engine opened: its type, its question and the page that asked it."""

    type: str
    message: str
    url: str


class CdpGate:
    """One client connection's gate: decides its gated commands and remembers its open dialogs."""

    def __init__(
        self, mux: CdpMux, record: GateRecord, secret_documents: set[SecretDocument]
    ) -> None:
        self._inspect = PageInspector(mux)
        self._record = record
        self._secret_documents = secret_documents
        # CDP session -> (dialog type, its message) while a JavaScript dialog is open there.
        self._dialogs: dict[str, OpenDialog] = {}
        # CDP session -> the page target it drives, from the engine's attach events.
        self._pages: dict[str, str] = {}
        self._dialog_waiters: list[asyncio.Future[OpenDialog]] = []

    async def close(self) -> None:
        """Release what the gate attached to read the page."""
        await self._inspect.close()

    def note_event(self, frame: CdpFrame) -> None:
        """Track the dialogs the engine opens and closes, so answering one is decided by its type."""
        method = frame.get("method")
        session = _session_of(frame)
        if method == _ATTACHED:
            params = _params(frame)
            attached, info = params.get("sessionId"), params.get("targetInfo")
            target = info.get("targetId") if isinstance(info, dict) else None
            if isinstance(attached, str) and isinstance(target, str):
                self._pages[attached] = target
        elif method == _DIALOG_OPENING:
            params = _params(frame)
            opened = OpenDialog(
                str(params.get("type", "")),
                str(params.get("message", "")),
                str(params.get("url", "")),
            )
            self._dialogs[session] = opened
            waiters, self._dialog_waiters = self._dialog_waiters, []
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_result(opened)
        elif method == _DIALOG_CLOSED:
            self._dialogs.pop(session, None)

    def _page(self, session: str) -> str:
        """Return the page a session drives; one attached before this connection keys by itself."""
        return self._pages.get(session, session)

    def next_dialog(self) -> asyncio.Future[OpenDialog]:
        """Resolve with the next JavaScript dialog the engine opens."""
        waiter: asyncio.Future[OpenDialog] = asyncio.get_running_loop().create_future()
        self._dialog_waiters.append(waiter)
        return waiter

    def _refuse_unreadable(self, exc: Exception) -> Refusal:
        # The gate's own reason is worth saying; an engine's error object is not the executor's.
        reason = str(exc) if isinstance(exc, GateUnreadable) else type(exc).__name__
        return self._record.refuse(
            RefusalKind.FORBIDDEN,
            f"The page could not be checked before this step ({reason}); try again",
        )

    async def hold_secret_read(self, message: CdpFrame) -> Refusal | None:
        """Hold page JavaScript, reads included, on a document GAIA typed a secret into until GAIA checks it."""
        if not self._secret_documents:
            return None
        session = _session_of(message)
        try:
            document = await self._inspect.document(session)
        except (CdpCommandError, KeyError, CDPTimeoutError) as exc:
            return self._refuse_unreadable(exc)
        code = _code_of(message)
        key = PermitKey(self._page(session), _SECRET_READ, code_hash(code))
        if document not in self._secret_documents or self._record.holds(key):
            return None
        return await self._hold_code(session, SECRET_PAGE_READ, code, key)

    def prepare_evaluation(self, message: CdpFrame) -> tuple[CdpFrame, bool]:
        """Return the evaluation to send and whether it runs side-effect free (no permit for its code)."""
        code = _code_of(message)
        key = PermitKey(self._page(_session_of(message)), "code", code_hash(code))
        if self._record.take(key):
            return message, False
        guarded = dict(message)
        guarded["params"] = {**_params(message), "throwOnSideEffect": True}
        return guarded, True

    async def refuse_side_effect(self, message: CdpFrame) -> Refusal:
        """Keep the refusal of an evaluation V8 stopped for a side effect: the classifier decides it."""
        session = _session_of(message)
        code = _code_of(message)
        key = PermitKey(self._page(session), "code", code_hash(code))
        try:
            typed_only = await self._inspect.typed_only_field(session)
        except (CdpCommandError, CDPTimeoutError, ValidationError) as exc:
            return self._refuse_unreadable(exc)
        if typed_only is not None:
            # Page JavaScript could fill a field only a secret may: the user decides, never the judge.
            return await self._hold_code(
                session, JS_ON_TYPED_ONLY_PAGE, code, key, RefusalKind.NEEDS_APPROVAL
            )
        return await self._hold_code(
            session, "Run page JavaScript that changes the page", code, key
        )

    async def as_fresh_load(self, message: CdpFrame) -> CdpFrame | Refusal:
        """Return a reload as a load of the page's address, which never re-posts a form; refused when unreadable."""
        session = _session_of(message)
        try:
            url = await self._inspect.url(session)
        except (CdpCommandError, CDPTimeoutError) as exc:
            return self._refuse_unreadable(exc)
        return {**message, "method": NAVIGATE_METHOD, "params": {"url": url}}

    def dispatched(self, message: CdpFrame) -> None:
        """Note the engine answered a command it let through, closing an approved step's confirm once its gesture ends.

        A click's confirm opens on its release, and Chrome holds the release's reply until
        the dialog closes: a press (or key down) leaves the permit for the release that follows.
        """
        if _params(message).get("type") in _PRESS_EVENTS | _TYPING_KEY_EVENTS:
            return
        self._record.end_dialog_follow(self._page(_session_of(message)))

    async def check(self, message: CdpFrame) -> Refusal | None:
        """Return the refusal for a gated, non-evaluation command, or None to let it through."""
        rule = rule_for(message.get("method"))
        try:
            match rule:
                case CdpRule.POINTER:
                    return await self._check_pointer(message)
                case CdpRule.KEY:
                    return await self._check_key(message)
                case CdpRule.TYPE:
                    return await self._check_typing(message)
                case CdpRule.DIALOG:
                    return self._check_dialog(message)
        except (CdpCommandError, GateUnreadable, KeyError, CDPTimeoutError) as exc:
            return self._refuse_unreadable(exc)
        # A batch's focus, scroll and box reads come here too: nothing the gate decides.
        return None

    async def _check_pointer(self, message: CdpFrame) -> Refusal | None:
        params = _params(message)
        if params.get("type") not in _PRESS_EVENTS:
            return None
        session = _session_of(message)
        located = await self._inspect.element_at(
            session, float(params.get("x", 0)), float(params.get("y", 0))
        )
        if located is None:
            return None
        return self._decide(session, "click", located, (Gesture.CLICK,), verb="Click")

    async def _check_key(self, message: CdpFrame) -> Refusal | None:
        params = _params(message)
        if params.get("type") not in _TYPING_KEY_EVENTS:
            return None
        gestures = _key_gestures(params)
        if not gestures and not _types_text(params):
            return None
        session = _session_of(message)
        located = await self._inspect.focused(session)
        if located is None:
            return None
        if gestures:
            action = "enter" if Gesture.ENTER in gestures else "space"
            verb = "Press Enter in" if action == "enter" else "Press Space on"
            return self._decide(session, action, located, gestures, verb=verb)
        return self._typing_refusal(located)

    async def _check_typing(self, message: CdpFrame) -> Refusal | None:
        located = await self._inspect.focused(_session_of(message))
        return self._typing_refusal(located) if located is not None else None

    def _typing_refusal(self, located: Located) -> Refusal | None:
        step = typed_by_gaia_only(located.element)
        if step is None:
            return None
        return self._record.refuse(
            RefusalKind.USER_ONLY,
            f'Type into "{located.element.label}": only the user\'s own secret or words go there '
            "(type_secret)",
            url=located.element.document_url,
            category=step.value,
        )

    def _decide(
        self,
        session: str,
        action: str,
        located: Located,
        gestures: tuple[Gesture, ...],
        *,
        verb: str,
    ) -> Refusal | None:
        element = located.element
        summary = f'{verb} "{element.label}"' if element.label else f"{verb} the {element.tag}"
        only_users = user_only_step(element)
        if only_users is not None:
            return self._record.refuse(
                RefusalKind.USER_ONLY,
                summary,
                url=element.document_url,
                category=only_users.value,
            )
        kind = final_kind(element, *gestures)
        if kind is None:
            return None
        key = PermitKey(self._page(session), action, str(located.backend_node_id))
        if self._record.take(key):
            self._record.follow_with_dialog(self._page(session))
            return None
        if terms := accepted_terms(element):
            summary = f"{summary}, accepting {'; '.join(terms)}"
        return self._record.refuse(
            RefusalKind.NEEDS_APPROVAL,
            summary,
            url=element.document_url,
            category=kind.value,
            permit=key,
        )

    def _check_dialog(self, message: CdpFrame) -> Refusal | None:
        params = _params(message)
        if not params.get("accept"):
            return None
        session = _session_of(message)
        opened = self._dialogs.get(session)
        if opened is None or opened.type not in _COMMITTING_DIALOGS:
            return None
        key = dialog_permit(self._page(session))
        if self._record.take(key):
            return None
        kind = label_kind(opened.message)
        return self._record.refuse(
            RefusalKind.NEEDS_APPROVAL,
            f'Answer OK to the page\'s question "{opened.message}"',
            url=opened.url,
            # A question whose words name no final step is one the user reads every time.
            category=kind.value if kind else "",
            permit=key,
        )

    async def _hold_code(
        self,
        session: str,
        summary: str,
        code: str,
        key: PermitKey,
        kind: RefusalKind = RefusalKind.NEEDS_CHECK,
    ) -> Refusal:
        """Hold page JavaScript on the page it would run on; refuse it when that page is unreadable."""
        try:
            url = await self._inspect.url(session)
        except (CdpCommandError, CDPTimeoutError) as exc:
            return self._refuse_unreadable(exc)
        return self._record.refuse(kind, summary, url=url, code=code, permit=key)
