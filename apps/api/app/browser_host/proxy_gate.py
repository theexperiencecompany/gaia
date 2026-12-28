"""The final-step gate on the sandbox's CDP connection: decides each gated command from the page.

cdp_policy.py says which commands are gated; this reads the page through
page_inspector.py and decides with irreversible.py and user_only.py. A stopped command is kept in the
session's GateRecord and answered with a CDP error naming the refusal's id, which the
sandbox relays to the API; a permit the API armed for that exact action lets it through
once. Anything the gate cannot read is refused: the gate fails closed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
from typing import Any, cast

from pydantic import ValidationError

from app.browser_host.attaching import FileParts, FileRefused, HeldFile, SessionFiles
from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
)
from app.browser_host.cdp_policy import (
    DIALOG_CLOSED,
    DIALOG_OPENING,
    NAVIGATE_METHOD,
    CdpRule,
    rule_for,
)
from app.browser_host.cdp_shapes import (
    AttachedEvent,
    CommandParams,
    DialogOpeningEvent,
    EvaluationReply,
    EventHead,
    GatedCommand,
    OpenDialog,
)
from app.browser_host.gate_records import (
    GateRecord,
    Held,
    PermitAction,
    PermitKey,
    Refusal,
    SecretDocument,
    code_hash,
    dialog_permit,
)
from app.browser_host.held_sends import HeldSends, Press
from app.browser_host.irreversible import (
    Gesture,
    accepted_terms,
    final_kind,
    is_field,
    label_kind,
    plainly_harmless,
)
from app.browser_host.page_inspector import GateUnreadable, Located, PageInspector
from app.browser_host.sandbox_wire import (
    CALL_FUNCTION_METHOD,
    FILE_PART_METHOD,
    MOUSE_PRESSED,
    PICK_VALUE_FUNCTION,
    REFUSAL_KEY,
    RefusalKind,
    RefusalNote,
)
from app.browser_host.shared_clipboard import MIDDLE_BUTTON, pastes
from app.browser_host.user_only import typed_by_gaia_only, user_only_step
from app.constants.browser import (
    CHANGING_PAGE_JS,
    SECRET_PAGE_READ,
    IrreversibleKind,
)
from app.utils.background_tasks import spawn_background_task

#: Held page JavaScript on a page with a password or one-time-code field: the user approves it.
JS_ON_TYPED_ONLY_PAGE = "Run page JavaScript on a page with a password or one-time-code field"
#: CDP's implementation-defined server-error code, used for a refused command.
CDP_REFUSED_CODE = -32000
#: What V8 says when a side-effect-free evaluation would have changed something.
_SIDE_EFFECT_ERROR = "EvalError: Possible side-effect in debug-evaluate"
_PRESS_EVENTS = frozenset({MOUSE_PRESSED})
_TYPING_KEY_EVENTS = frozenset({"keyDown", "rawKeyDown", "char"})
_ENTER_KEYS = frozenset({"Enter", "NumpadEnter"})
_LINE_BREAKS = "\r\n"
_SPACE_KEYS = frozenset({" ", "Space", "Spacebar"})
#: Dialogs whose OK commits something; an alert's OK only closes it.
_COMMITTING_DIALOGS = frozenset({"confirm", "prompt", "beforeunload"})
_ATTACHED = "Target.attachedToTarget"
#: Why typing into a field only the user's own secret or words may fill was refused; names the tool.
TYPED_ONLY_SUMMARY = (
    'Type into "{label}": only the user\'s own secret or words go there (type_secret)'
)


#: Sends a command the gate let through to the engine and returns the engine's reply.
Send = Callable[[CdpFrame], Awaitable[CdpFrame]]
#: What the gate cannot read the page through: it refuses the command (fails closed).
_UNREADABLE = (CdpCommandError, GateUnreadable, ValidationError, CDPTimeoutError)
#: Hands a file field the files at these paths, as picking them in a file dialog does.
SET_FILES_METHOD = "DOM.setFileInputFiles"
#: The clipboard is the engine's, so it can hold what another user copied.
PASTE_REFUSED = "Pasting is not available in this browser; type the text instead"
MIDDLE_CLICK_REFUSED = (
    "Middle clicks are not available in this browser; Ctrl+click opens a link in a new tab"
)


def refusal_reply(message_id: int | None, reason: str, refusal: Refusal | None = None) -> CdpFrame:
    """Build the CDP error a refused command gets; data carries the refusal for the sandbox to relay."""
    error: dict[str, Any] = {"code": CDP_REFUSED_CODE, "message": reason}
    if refusal is not None:
        note = RefusalNote(
            refusal_id=refusal.refusal_id, kind=refusal.kind, summary=refusal.summary
        )
        error["data"] = json.dumps({REFUSAL_KEY: note})
    return {"id": message_id, "error": error}


def _code_of(command: GatedCommand) -> str:
    """Return the JavaScript a command runs; a function call names the object and arguments it runs on."""
    params = command.params
    if command.method != CALL_FUNCTION_METHOD:
        return params.expression
    binding = json.dumps([params.object_id, params.arguments])
    return f"({params.function_declaration}).apply(...{binding})"


def picks_a_value(command: GatedCommand) -> bool:
    """Whether a command runs GAIA's own picker on one element with one plain text: it can only set a value."""
    params = command.params
    if command.method != CALL_FUNCTION_METHOD or params.function_declaration != PICK_VALUE_FUNCTION:
        return False
    match params.arguments:
        case [{"value": str()}]:
            return True
        case _:
            return False


def _key_gestures(params: CommandParams) -> tuple[Gesture, ...]:
    # Any line break in the text is an Enter to the engine, wherever it sits ("a\r", "\r\r").
    if params.key in _ENTER_KEYS or any(c in params.text for c in _LINE_BREAKS):
        return (Gesture.ENTER,)
    if params.key in _SPACE_KEYS or params.text == " ":
        return (Gesture.CLICK,)
    return ()


def _types_text(params: CommandParams) -> bool:
    return bool(params.text) and params.text.isprintable()


def is_side_effect_reply(reply: CdpFrame) -> bool:
    """Whether an evaluation's reply is V8 refusing it for a side effect."""
    try:
        evaluation = EvaluationReply.model_validate(reply).result
    except ValidationError:
        # A reply of another shape is not V8's refusal: the client gets it as the engine sent it.
        return False
    description = evaluation.result.description if evaluation is not None else None
    return description is not None and description.startswith(_SIDE_EFFECT_ERROR)


class CdpGate:
    """One client connection's gate: decides its gated commands and remembers its open dialogs."""

    def __init__(
        self,
        mux: CdpMux,
        record: GateRecord,
        secret_documents: set[SecretDocument],
        files: SessionFiles,
        send: Send,
        sends: HeldSends | None = None,
    ) -> None:
        self._inspect = PageInspector(mux)
        self._send = send
        self._record = record
        self._secret_documents = secret_documents
        # CDP session -> (dialog type, its message) while a JavaScript dialog is open there.
        self._dialogs: dict[str, OpenDialog] = {}
        # CDP session -> the page target it drives, from the engine's attach events.
        self._pages: dict[str, str] = {}
        self._dialog_waiters: list[asyncio.Future[OpenDialog]] = []
        self._parts = FileParts()
        self._files = files
        self._sends = sends
        # The WebSockets open on each CDP session: what goes over one cannot be held.
        self._sockets: dict[str, set[str]] = {}

    async def close(self) -> None:
        """Release what the gate attached to read the page."""
        await self._inspect.close()

    def note_event(self, frame: CdpFrame) -> None:
        """Track the dialogs the engine opens and closes, so answering one is decided by its type."""
        head = EventHead.model_validate(frame)
        if head.method == _ATTACHED:
            attached = AttachedEvent.model_validate(frame).params
            if attached.session_id is not None and attached.target_info is not None:
                self._pages[attached.session_id] = attached.target_info.target_id
                if self._sends is not None:
                    spawn_background_task(self._show_every_request(attached.session_id))
        elif head.method == "Network.webSocketCreated":
            self._sockets.setdefault(head.session_id, set()).add(frame["params"]["requestId"])
        elif head.method == "Network.webSocketClosed":
            self._sockets.get(head.session_id, set()).discard(frame["params"]["requestId"])
        elif head.method == DIALOG_OPENING:
            opened = DialogOpeningEvent.model_validate(frame).params
            self._dialogs[head.session_id] = opened
            waiters, self._dialog_waiters = self._dialog_waiters, []
            for waiter in waiters:
                if not waiter.done():
                    waiter.set_result(opened)
        elif head.method == DIALOG_CLOSED:
            self._dialogs.pop(head.session_id, None)

    async def _show_every_request(self, session: str) -> None:
        """Have a page's requests skip its service worker, which would send them unseen."""
        for method, params in (
            ("Network.enable", {}),
            ("Network.setBypassServiceWorker", {"bypass": True}),
        ):
            await self._send({"method": method, "sessionId": session, "params": params})

    async def _settle_sends(self, command: GatedCommand) -> Refusal | None:
        """Return the refusal of a press judged final; with wait, once everything sent is judged."""
        if self._sends is None:
            return None
        return await self._sends.settle(wait=command.params.wait)

    def _holds_sends(self, session: str) -> HeldSends | None:
        """Return what holds this page's requests; None when it can send past it."""
        return None if self._sockets.get(session) else self._sends

    def _page(self, session: str) -> str:
        """Return the page a session drives; one attached before this connection keys by itself."""
        return self._pages.get(session, session)

    def next_dialog(self) -> asyncio.Future[OpenDialog]:
        """Resolve with the next JavaScript dialog the engine opens."""
        waiter = cast("asyncio.Future[OpenDialog]", asyncio.get_running_loop().create_future())
        self._dialog_waiters.append(waiter)
        return waiter

    def _refuse_unreadable(self, exc: Exception) -> Refusal:
        # The gate's own reason is worth saying; an engine's error object is not the executor's.
        reason = str(exc) if isinstance(exc, GateUnreadable) else type(exc).__name__
        return self._record.refuse(
            RefusalKind.FORBIDDEN,
            f"The page could not be checked before this step ({reason}); try again",
        )

    async def run(self, message: CdpFrame) -> CdpFrame | Refusal:
        """Run one gated command: the engine's reply, or the refusal that stopped it before the engine."""
        try:
            command = GatedCommand.model_validate(message)
            match rule_for(command.method):
                case CdpRule.RELOAD:
                    return await self._reload(command, message)
                case CdpRule.EVALUATE:
                    return await self._evaluate(command, message)
                case CdpRule.FILE:
                    return await self._file(command)
                case CdpRule.SENDS:
                    held = await self._settle_sends(command)
                    return held if held is not None else {"result": {}}
                case _:
                    refusal = await self._check_input(command)
        except _UNREADABLE as exc:
            return self._refuse_unreadable(exc)
        if refusal is not None:
            return refusal
        try:
            return await self._send(message)
        finally:
            self._dispatched(command)

    async def _check_input(self, command: GatedCommand) -> Refusal | None:
        """Return why a press, a key, typing or a dialog's answer is stopped; None when it may go through."""
        match rule_for(command.method):
            case CdpRule.POINTER:
                refusal = await self._check_pointer(command)
            case CdpRule.KEY:
                refusal = await self._check_key(command)
            case CdpRule.TYPE:
                refusal = await self._check_typing(command)
            case CdpRule.DIALOG:
                refusal = self._check_dialog(command)
            case _:
                # A batch's focus, scroll and box reads come here too: nothing the gate decides.
                refusal = None
        return refusal

    async def _reload(self, command: GatedCommand, message: CdpFrame) -> CdpFrame:
        """Reload as a load of the page's address, which never re-posts a form."""
        url = await self._inspect.url(command.session_id)
        return await self._send({**message, "method": NAVIGATE_METHOD, "params": {"url": url}})

    async def _evaluate(self, command: GatedCommand, message: CdpFrame) -> CdpFrame | Refusal:
        """Run page JavaScript side-effect free unless its code is permitted; hold what V8 stops."""
        if picks_a_value(command):
            return await self._send(message)
        session = command.session_id
        code = _code_of(command)
        held = await self._hold_secret_read(session, code)
        if held is not None:
            return held
        key = PermitKey(self._page(session), PermitAction.CODE, code_hash(code))
        if self._record.take(key):
            if self._sends is not None:
                self._sends.commits_nothing()
            return await self._send(message)
        params = command.params.model_dump(by_alias=True, exclude_unset=True)
        reply = await self._send({**message, "params": {**params, "throwOnSideEffect": True}})
        if not is_side_effect_reply(reply):
            return reply
        if await self._inspect.typed_only_field(session) is not None:
            # Page JavaScript could fill a field only a secret may: the user decides, never the judge.
            return await self._hold_code(
                session, JS_ON_TYPED_ONLY_PAGE, code, key, RefusalKind.NEEDS_APPROVAL
            )
        return await self._hold_code(session, CHANGING_PAGE_JS, code, key)

    async def _file(self, command: GatedCommand) -> CdpFrame | Refusal:
        """Keep one more part of a file, or attach the file the parts make up."""
        try:
            if command.method == FILE_PART_METHOD:
                return {"result": {"held": self._parts.add(command.params.data)}}
            file = self._parts.take(command.params.name)
        except FileRefused as exc:
            return self._record.refuse(RefusalKind.FORBIDDEN, str(exc))
        return await self._attach(command, file)

    async def _attach(self, command: GatedCommand, file: HeldFile) -> CdpFrame | Refusal:
        """Put a file in a field once the user approved exactly that file there: a site may take it at once."""
        session, field = command.session_id, command.params.object_id or ""
        node = await self._inspect.node_of(field, session)
        key = PermitKey(self._page(session), PermitAction.ATTACH, f"{node}:{file.digest}")
        if not self._record.take(key):
            return self._record.refuse(
                RefusalKind.NEEDS_APPROVAL,
                file.summary,
                url=await self._inspect.url(session),
                step=IrreversibleKind.SEND,
                permit=key,
            )
        kept = await self._inspect.kept_files(field, session)
        await asyncio.to_thread(self._files.put, file)
        return await self._send(
            {
                "method": SET_FILES_METHOD,
                "sessionId": session,
                "params": {
                    "objectId": field,
                    "files": self._files.paths([*kept, file.name]),
                },
            }
        )

    async def _hold_secret_read(self, session: str, code: str) -> Refusal | None:
        """Hold page JavaScript, reads included, on a document GAIA typed a secret into until GAIA checks it."""
        if not self._secret_documents:
            return None
        document = await self._inspect.document(session)
        key = PermitKey(self._page(session), PermitAction.SECRET_READ, code_hash(code))
        if document not in self._secret_documents or self._record.holds(key):
            return None
        return await self._hold_code(session, SECRET_PAGE_READ, code, key)

    def _dispatched(self, command: GatedCommand) -> None:
        """Close an approved step's confirm once its gesture ends.

        A click's confirm opens on its release, and Chrome holds the release's reply until
        the dialog closes: a press (or key down) leaves the permit for the release that follows.
        """
        if command.params.type in _PRESS_EVENTS | _TYPING_KEY_EVENTS:
            return
        self._record.end_dialog_follow(self._page(command.session_id))

    async def _check_pointer(self, command: GatedCommand) -> Refusal | None:
        params = command.params
        if params.button == MIDDLE_BUTTON:
            return self._record.refuse(RefusalKind.FORBIDDEN, MIDDLE_CLICK_REFUSED)
        if params.type not in _PRESS_EVENTS:
            return None
        session = command.session_id
        located = await self._inspect.element_at(session, params.x, params.y)
        if located is None:
            return None
        return await self._decide(
            session, PermitAction.CLICK, located, (Gesture.CLICK,), verb="Click"
        )

    async def _check_key(self, command: GatedCommand) -> Refusal | None:
        params = command.params
        if pastes(params.windows_virtual_key_code, params.modifiers, params.commands):
            return self._record.refuse(RefusalKind.FORBIDDEN, PASTE_REFUSED)
        if params.type not in _TYPING_KEY_EVENTS:
            return None
        gestures = _key_gestures(params)
        if not gestures and not _types_text(params):
            return None
        session = command.session_id
        located = await self._inspect.focused(session)
        if located is None:
            return None
        types_a_space = gestures == (Gesture.CLICK,) and is_field(located.element)
        if gestures and not types_a_space:
            action = PermitAction.ENTER if Gesture.ENTER in gestures else PermitAction.SPACE
            verb = "Press Enter in" if action is PermitAction.ENTER else "Press Space on"
            return await self._decide(session, action, located, gestures, verb=verb)
        return self._typing_refusal(located)

    async def _check_typing(self, command: GatedCommand) -> Refusal | None:
        located = await self._inspect.focused(command.session_id)
        return self._typing_refusal(located) if located is not None else None

    def _typing_refusal(self, located: Located) -> Refusal | None:
        if self._sends is not None:
            self._sends.commits_nothing()
        step = typed_by_gaia_only(located.element)
        if step is None:
            return None
        return self._record.refuse(
            RefusalKind.USER_ONLY,
            TYPED_ONLY_SUMMARY.format(label=located.element.label),
            url=located.element.document_url,
            step=step,
        )

    async def _decide(
        self,
        session: str,
        action: PermitAction,
        located: Located,
        gestures: tuple[Gesture, ...],
        *,
        verb: str,
    ) -> Refusal | None:
        """Let a press through, stop it as a final or user-only step, or hold it for GAIA to judge."""
        element = located.element
        summary = f'{verb} "{element.label}"' if element.label else f"{verb} the {element.tag}"
        only_users = user_only_step(element)
        if only_users is not None:
            return self._record.refuse(
                RefusalKind.USER_ONLY,
                summary,
                url=element.document_url,
                step=only_users,
            )
        sends = self._holds_sends(session)
        if sends is not None:
            if terms := accepted_terms(element):
                summary = f"{summary}, accepting {'; '.join(terms)}"
            described = json.loads(await self._described(located, verb))
            suspect = final_kind(element, *gestures) is not None
            page = self._page(session)
            sends.pressed(Press(page, element.document_url, described, summary, suspect))
            return None
        kind = final_kind(element, *gestures)
        if kind is None and plainly_harmless(element, *gestures):
            return None
        key = PermitKey(self._page(session), action, str(located.backend_node_id))
        if self._record.take(key):
            self._record.follow_with_dialog(key)
            return None
        if kind is None:
            return self._record.refuse(
                RefusalKind.NEEDS_CHECK,
                summary,
                url=element.document_url,
                held=Held(control=await self._described(located, verb)),
                permit=key,
            )
        if terms := accepted_terms(element):
            summary = f"{summary}, accepting {'; '.join(terms)}"
        return self._record.refuse(
            RefusalKind.NEEDS_APPROVAL,
            summary,
            url=element.document_url,
            step=kind,
            permit=key,
        )

    async def _described(self, located: Located, verb: str) -> str:
        """Describe a control for the judge: what it is, the form it is in and what the page shows around it."""
        element, near = located.element, await self._inspect.surroundings(located)
        form = element.form
        control = {
            "press": verb,
            "label": element.label,
            "tag": element.tag,
            "type": element.input_type,
            "role": element.role,
            "markup": near.markup,
            "form_fields": [
                " ".join(filter(None, (field.type, field.autocomplete))) for field in form.fields
            ]
            if form
            else [],
            "form_button": form.default_button.label if form and form.default_button else "",
            "page_title": near.title,
            "text_around": near.around,
        }
        return json.dumps(control, ensure_ascii=False)

    def _check_dialog(self, command: GatedCommand) -> Refusal | None:
        if not command.params.accept:
            return None
        session = command.session_id
        opened = self._dialogs.get(session)
        if opened is None or opened.type not in _COMMITTING_DIALOGS:
            return None
        sends = self._holds_sends(session)
        if sends is not None:
            sends.answered(self._page(session), opened.url, opened.message)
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
            step=kind,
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
        """Hold page JavaScript on the page it would run on."""
        url = await self._inspect.url(session)
        return self._record.refuse(kind, summary, url=url, held=Held(code=code), permit=key)
