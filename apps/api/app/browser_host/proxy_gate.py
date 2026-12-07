"""The final-step gate on the sandbox's CDP connection: decides each gated command from the page.

cdp_policy.py says which commands are gated; this reads the page through
page_inspector.py and decides with irreversible.py and user_only.py. A stopped command is kept in the
session's GateRecord and answered with a CDP error naming the refusal's id, which the
sandbox relays to the API; a permit the API armed for that exact action lets it through
once. Anything the gate cannot read is refused: the gate fails closed.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, NamedTuple

from pydantic import ValidationError

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
)
from app.browser_host.cdp_policy import (
    NAVIGATE_METHOD,
    CdpRule,
    rule_for,
)
from app.browser_host.gate_records import (
    GateRecord,
    PermitAction,
    PermitKey,
    Refusal,
    SecretDocument,
    code_hash,
    dialog_permit,
)
from app.browser_host.page_inspector import GateUnreadable, Located, PageInspector
from app.browser_host.sandbox_wire import CALL_FUNCTION_METHOD, REFUSAL_KEY, RefusalKind
from app.services.browser.irreversible import (
    Gesture,
    accepted_terms,
    final_kind,
    label_kind,
)
from app.services.browser.user_only import typed_by_gaia_only, user_only_step

#: Held page JavaScript on a page with a password or one-time-code field: the user approves it.
JS_ON_TYPED_ONLY_PAGE = "Run page JavaScript on a page with a password or one-time-code field"
#: CDP's implementation-defined server-error code, used for a refused command.
CDP_REFUSED_CODE = -32000
#: What V8 says when a side-effect-free evaluation would have changed something.
_SIDE_EFFECT_ERROR = "EvalError: Possible side-effect in debug-evaluate"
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
#: Why the gate held page JavaScript on a document holding a secret GAIA typed (the judge reads it).
SECRET_PAGE_READ = "Run page JavaScript on a page holding a password GAIA typed"  # nosec B105 -- a refusal summary, not a credential


def refusal_reply(message_id: int | None, reason: str, refusal: Refusal | None = None) -> CdpFrame:
    """Build the CDP error a refused command gets; data carries the refusal for the sandbox to relay."""
    error: dict[str, Any] = {"code": CDP_REFUSED_CODE, "message": reason}
    if refusal is not None:
        error["data"] = json.dumps(
            {
                REFUSAL_KEY: refusal.refusal_id,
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
        key = PermitKey(self._page(session), PermitAction.SECRET_READ, code_hash(code))
        if document not in self._secret_documents or self._record.holds(key):
            return None
        return await self._hold_code(session, SECRET_PAGE_READ, code, key)

    def prepare_evaluation(self, message: CdpFrame) -> tuple[CdpFrame, bool]:
        """Return the evaluation to send and whether it runs side-effect free (no permit for its code)."""
        code = _code_of(message)
        key = PermitKey(self._page(_session_of(message)), PermitAction.CODE, code_hash(code))
        if self._record.take(key):
            return message, False
        guarded = dict(message)
        guarded["params"] = {**_params(message), "throwOnSideEffect": True}
        return guarded, True

    async def refuse_side_effect(self, message: CdpFrame) -> Refusal:
        """Keep the refusal of an evaluation V8 stopped for a side effect: the classifier decides it."""
        session = _session_of(message)
        code = _code_of(message)
        key = PermitKey(self._page(session), PermitAction.CODE, code_hash(code))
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
        return self._decide(session, PermitAction.CLICK, located, (Gesture.CLICK,), verb="Click")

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
            action = PermitAction.ENTER if Gesture.ENTER in gestures else PermitAction.SPACE
            verb = "Press Enter in" if action is PermitAction.ENTER else "Press Space on"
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
        action: PermitAction,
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
