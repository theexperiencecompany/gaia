"""GAIA's browser-harness helpers, loaded into the REPL worker over the stock ones (helpers._load_agent_helpers).

Typing, keys and clicks go to the browser host as one Gaia.batch: a field costs one round
trip instead of three per character. The host's gate answers a command it stopped with
a CDP error whose data names the refusal; these helpers turn it into what the cell sees:
page JavaScript with a side effect is checked by GAIA and retried once allowed, a final
step stops the cell until the user approves it, and a user-only step stops it for good.
"""

from __future__ import annotations

import ast
import json
import os
import socket

from browser_harness import helpers as _harness

# Private: browser-harness copies every public name of this module into the cell.
import sandbox_wire as _wire

#: The helpers browser-harness loads over its own: it takes every public name of this module.
__all__ = ["cdp", "click_at_xy", "fill_input", "gaia_type_secret", "press_key", "type_text"]
#: The runner's socket: questions a cell asks GAIA (a check, a secret to type) go through it.
_RUNNER_SOCKET = os.environ.get("BU_GAIA_SOCKET", "")
#: The longest GAIA takes to answer a question: a check runs a model, a secret is typed by the host.
_ANSWER_TIMEOUT_SECONDS = 60.0
#: Modifier bits: Alt, Ctrl, Meta turn a key into a shortcut; Shift is 8.
_SHORTCUT_MODIFIERS = 1 | 2 | 4
_SHIFT = 8
#: The holds one page-JavaScript call can meet: a read on a page holding a secret, then its change to the page.
_HOLDS_PER_CALL = 2


class GaiaRefusal(RuntimeError):
    """A step the browser host stopped: the cell ends here; its message says what happens next."""

    def __init__(self, kind: str, refusal_id: str, summary: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.refusal_id = refusal_id
        self.summary = summary


def _ask(question: _wire.CheckQuestion | _wire.TypeSecretQuestion | _wire.RefusedQuestion):
    """Ask GAIA through the runner and return its answer."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(_ANSWER_TIMEOUT_SECONDS)
        conn.connect(_RUNNER_SOCKET)
        conn.sendall(json.dumps({"op": "ask", "ask": question}).encode() + b"\n")
        line = conn.makefile("rb").readline()
    if not line:
        raise ConnectionError("GAIA's browser runner closed without answering")
    return json.loads(line)


def _refusal(error: BaseException | dict) -> tuple[_wire.RefusalNote, str] | None:
    """The gate's refusal a CDP error carries, with the error's message; None for any other error."""
    if isinstance(error, dict):
        payload = error
    else:
        # browser-harness 0.1.13 (pinned by browser-use 1.0.9) raises RuntimeError(error dict): str() is its repr.
        try:
            payload = ast.literal_eval(str(error))
        except (ValueError, SyntaxError):
            return None
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, str) or _wire.REFUSAL_KEY not in data:
        return None
    return json.loads(data)[_wire.REFUSAL_KEY], payload.get("message", "")


def _stop(note: _wire.RefusalNote, message: str) -> GaiaRefusal:
    """Report a stopped step to the runner and return the exception that ends the cell."""
    _ask(_wire.RefusedQuestion(type=_wire.Question.REFUSED, refusal=note))
    kind, refusal_id, summary = note["kind"], note["refusal_id"], note["summary"]
    if kind == _wire.RefusalKind.NEEDS_APPROVAL:
        message = (
            f"Stopped before a final step: {summary}. It needs the user's approval: call "
            f"{_wire.SUBMIT_CALL.format(refusal_id=refusal_id)}, then repeat exactly this step."
        )
    else:
        message = f"Refused: {message}"
    return GaiaRefusal(kind, refusal_id, summary, message)


def _checked(run):
    """Run a page-JavaScript call; each hold the gate puts on it is checked by GAIA and the call sent again once allowed."""
    checks = 0
    while True:
        try:
            return run()
        except RuntimeError as error:
            refused = _refusal(error)
            if refused is None:
                raise
        note, message = refused
        if note["kind"] != _wire.RefusalKind.NEEDS_CHECK or checks == _HOLDS_PER_CALL:
            raise _stop(note, message)
        answer = _ask(_wire.CheckQuestion(type=_wire.Question.CHECK, refusal_id=note["refusal_id"]))
        if not answer["permitted"]:
            held = _wire.RefusalNote(
                refusal_id=note["refusal_id"],
                kind=_wire.RefusalKind.NEEDS_APPROVAL,
                summary=answer["summary"] or note["summary"],
            )
            raise _stop(held, message)
        checks += 1


def _batch(commands: list[dict]) -> list[dict]:
    """Send commands as one Gaia.batch on the attached page; raise at the first one stopped or held by a dialog."""
    replies = _harness.cdp(_wire.BATCH_METHOD, commands=commands)["replies"]
    for reply in replies:
        if "dialog" in reply:
            dialog = reply["dialog"]
            raise RuntimeError(
                f"A JavaScript {dialog['type'] or 'dialog'} is open ({dialog['message'][:200]!r}): the "
                "page is frozen until it is handled. Accept or dismiss it: "
                'cdp("Page.handleJavaScriptDialog", accept=True) (or accept=False).'
            )
        if "error" in reply:
            refused = _refusal(reply["error"])
            if refused is None:
                raise RuntimeError(reply["error"])
            raise _stop(*refused)
    return replies


def _key(key: str, modifiers: int = 0) -> list[dict]:
    """The key events browser-harness's press_key sends for one key, as batch commands."""
    if key in _harness._KEYS:
        vk, code, text = _harness._KEYS[key]
    elif len(key) == 1:
        text = key
        resolved = _harness._printable_key(key)
        if resolved:
            code, vk, needs_shift = resolved
            if needs_shift and not modifiers & _SHORTCUT_MODIFIERS:
                modifiers |= _SHIFT
        else:
            code, vk = "", 0
    else:
        vk, code, text = 0, key, ""
    base = {"key": key, "code": code, "modifiers": modifiers, "windowsVirtualKeyCode": vk}
    printable = len(key) == 1 and bool(text) and not modifiers & _SHORTCUT_MODIFIERS
    down = base | ({} if printable or not text else {"text": text}) | {"type": "keyDown"}
    events = [down]
    if printable:
        events.append(base | {"type": "char", "text": text})
    events.append(base | {"type": "keyUp"})
    return [{"method": "Input.dispatchKeyEvent", "params": params} for params in events]


def _select_all() -> list[dict]:
    keys = {"key": "a", "code": "KeyA", "modifiers": _harness._select_all_modifier()}
    keys["windowsVirtualKeyCode"] = 65
    return [
        {
            "method": "Input.dispatchKeyEvent",
            "params": keys | {"type": "rawKeyDown", "commands": ["SelectAll"]},
        },
        {"method": "Input.dispatchKeyEvent", "params": keys | {"type": "keyUp"}},
    ]


def _object_id(selector: str) -> str | None:
    """The element a selector finds, as a remote object id; None when nothing matches."""
    found = _harness.cdp(
        "Runtime.evaluate", expression=f"document.querySelector({json.dumps(selector)})"
    )["result"]
    return found.get("objectId")


def cdp(method, session_id=None, **params):
    """Raw CDP; page JavaScript the gate holds is checked by GAIA and sent once more if allowed."""

    def send():
        return _stock_cdp(method, session_id=session_id, **params)

    return _checked(send) if method in _wire.PAGE_JS_METHODS else send()


def fill_input(selector, text, clear_first=True, timeout=0.0):
    """Focus the field, clear it and type text as real key events, in one round trip."""
    if timeout > 0 and not _harness.wait_for_element(selector, timeout=timeout):
        raise RuntimeError(f"fill_input: element not found: {selector!r}")
    object_id = _object_id(selector)
    if object_id is None:
        raise RuntimeError(f"fill_input: element not found: {selector!r}")
    commands = [{"method": "DOM.focus", "params": {"objectId": object_id}}]
    if clear_first:
        commands += [*_select_all(), *_key("Backspace")]
    for char in text:
        commands += _key(char)
    _batch(commands)


def press_key(key, modifiers=0):
    """Press one key (Enter, Tab, a character), its events in one round trip."""
    _batch(_key(key, modifiers))


def click_at_xy(x, y, button="left", clicks=1):
    """Press and release the mouse at (x, y), in one round trip."""
    mouse = {"x": x, "y": y, "button": button, "clickCount": clicks}
    _batch(
        [
            {"method": "Input.dispatchMouseEvent", "params": mouse | {"type": "mousePressed"}},
            {"method": "Input.dispatchMouseEvent", "params": mouse | {"type": "mouseReleased"}},
        ]
    )


def type_text(text):
    """Insert text into the focused field."""
    _batch([{"method": "Input.insertText", "params": {"text": text}}])


def gaia_type_secret(name, selector=None):
    """Type the user's secret name into the field (selector) or the focused one; GAIA types it, never this cell."""
    if selector is not None:
        object_id = _object_id(selector)
        if object_id is None:
            raise RuntimeError(f"type_secret: element not found: {selector!r}")
        _batch([{"method": "DOM.focus", "params": {"objectId": object_id}}])
    answer = _ask(_wire.TypeSecretQuestion(type=_wire.Question.TYPE_SECRET, name=name))
    if "error" in answer:
        raise RuntimeError(f"type_secret({name!r}): {answer['error']}")
    return f"typed {name} on {answer['typed']}"


#: The harness's own cdp(): every helper (js, page_info, wait_for_load) sends through it.
_stock_cdp = _harness.cdp
