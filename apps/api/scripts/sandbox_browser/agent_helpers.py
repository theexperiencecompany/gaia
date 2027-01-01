"""GAIA's browser-harness helpers, loaded into the REPL worker over the stock ones (helpers._load_agent_helpers).

Typing, keys and clicks go to the browser host as one Gaia.batch: a field costs one round
trip instead of three per character. The host's gate answers a command it stopped with
a CDP error whose data names the refusal; these helpers turn it into what the cell sees:
a step the gate holds for a check is judged by GAIA and sent again once allowed, a final
step stops the cell until the user approves it, and a user-only step stops it for good.
look, click and fill work by the numbers of the page list (page_list.py); after a cell that
acted, the runner prints what changed (gaia_after_cell).
"""

from __future__ import annotations

import ast
import base64
from collections.abc import Callable
import json
import mimetypes
import os
from pathlib import Path
import socket
import time
from typing import TypedDict, TypeVar, cast

from browser_harness import helpers as _harness

# Private: browser-harness copies every public name of this module into the cell.
import page_list as _page_list
import sandbox_wire as _wire

#: The helpers browser-harness loads over its own: it takes every public name of this module.
__all__ = [
    "attach",
    "cdp",
    "click",
    "click_at_xy",
    "fill",
    "fill_input",
    "gaia_after_cell",
    "gaia_press_named",
    "gaia_take_step",
    "gaia_type_secret",
    "goto_url",
    "look",
    "new_tab",
    "press_key",
    "save_download",
    "type_text",
]
#: The runner's socket: questions a cell asks GAIA (a check, a secret to type) go through it.
_RUNNER_SOCKET = os.environ.get("BU_GAIA_SOCKET", "")
#: The longest GAIA takes to answer a question: a check runs a model, a secret is typed by the host.
_ANSWER_TIMEOUT_SECONDS = 60.0
#: Modifier bits: Alt, Ctrl, Meta turn a key into a shortcut; Shift is 8.
_SHORTCUT_MODIFIERS = 1 | 2 | 4
_SHIFT = 8
#: The holds one command can meet: a read on a page holding a secret, then its change to the page.
_HOLDS_PER_CALL = 2
#: Whether the element the press would hit is the control itself, a part of it, or its label, across shadow roots.
_REACHES = """function(hit) {
  const within = (e, owner) => { for (; e; e = e.parentNode || e.host) if (e === owner) return true; return false; };
  return within(hit, this) || within(this, hit) || [...(this.labels || [])].some(l => within(hit, l));
}"""
#: The roles whose value is picked, not typed: a select, and Chrome's date, time, color and slider controls.
_PICKED_ROLES = frozenset({"select", "Date", "DateTime", "InputTime", "ColorWell", "slider"})

#: How long a file may take to come down before a cell gives up on it.
_DOWNLOAD_WAIT_SECONDS = 60.0
_DOWNLOAD_POLL_SECONDS = 0.3
#: The stops GAIA is asked about: a step it judges, and a final one the user may have approved already.
_ASKED_ABOUT = frozenset({_wire.RefusalKind.NEEDS_CHECK, _wire.RefusalKind.NEEDS_APPROVAL})
#: The roles of what a press acts on, as the page list names them.
_PRESSED_ROLES = frozenset({"button", "link", "checkbox", "switch", "menuitem", "tab"})
#: The downloads already told to the executor.
_said_downloads: set[str] = set()
#: The file field a control stands for: itself, its label's, or the one an upload button sits beside. Null when none or several do.
_FILE_FIELD = """function() {
  const files = 'input[type=file]';
  if (this.matches(files)) return this;
  if (this.control && this.control.matches(files)) return this.control;
  for (let e = this; e; e = e.parentElement) {
    const found = e.querySelectorAll(files);
    if (found.length) return found.length === 1 ? found[0] : null;
  }
  return null;
}"""
#: The kinds of file a field takes when this one is none of them; null when it takes it.
_REFUSES_FILE = """function(name, type) {
  const kinds = this.accept.toLowerCase().split(',').map(kind => kind.trim()).filter(Boolean);
  const takes = kind => kind.startsWith('.') ? name.toLowerCase().endsWith(kind)
    : kind.endsWith('/*') ? type.startsWith(kind.slice(0, -1)) : kind === type;
  return !kinds.length || kinds.some(takes) ? null : kinds.join(', ');
}"""

_T = TypeVar("_T")


class _Dialog(TypedDict):
    type: str
    message: str


class _Reply(TypedDict, total=False):
    """One command's reply in a Gaia.batch."""

    dialog: _Dialog
    error: dict[str, object]


class DialogOpen(RuntimeError):
    """A JavaScript dialog froze the page on a press."""


class GaiaRefusal(RuntimeError):
    """A step the browser host stopped: the cell ends here; its message says what happens next."""

    def __init__(self, kind: str, refusal_id: str, summary: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.refusal_id = refusal_id
        self.summary = summary


def _ask(
    question: _wire.CheckQuestion | _wire.TypeSecretQuestion | _wire.RefusedQuestion,
) -> object:
    """Ask GAIA through the runner and return its answer."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(_ANSWER_TIMEOUT_SECONDS)
        conn.connect(_RUNNER_SOCKET)
        conn.sendall(json.dumps(_wire.AskOp(op=_wire.RunnerOp.ASK, ask=question)).encode() + b"\n")
        line = conn.makefile("rb").readline()
    if not line:
        raise ConnectionError("GAIA's browser runner closed without answering")
    return json.loads(line)


def _refusal(error: BaseException | dict[str, object]) -> tuple[_wire.RefusalNote, str] | None:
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
    note = cast("dict[str, _wire.RefusalNote]", json.loads(data))[_wire.REFUSAL_KEY]
    return note, cast("str", payload.get("message", ""))


def _stop(note: _wire.RefusalNote, message: str) -> GaiaRefusal:
    """Report a stopped step to the runner and return the exception that ends the cell; GAIA words the stop."""
    _ask(_wire.RefusedQuestion(type=_wire.Question.REFUSED, refusal=note))
    return GaiaRefusal(note["kind"], note["refusal_id"], note["summary"], message)


def _let_through(note: _wire.RefusalNote, message: str) -> None:
    """Have GAIA judge a held step; return once it may go through, else end the cell at it."""
    question = _wire.CheckQuestion(type=_wire.Question.CHECK, refusal_id=note["refusal_id"])
    answer = cast("_wire.CheckAnswer | _wire.AnswerError", _ask(question))
    if "error" in answer:
        raise _stop(note, answer["error"])
    if not answer["permitted"]:
        raise _stop(note, message)


def _checked(run: Callable[[], _T]) -> _T:
    """Run a command; each hold the gate puts on it is judged by GAIA and the command sent again once allowed."""
    checks = 0
    while True:
        try:
            return run()
        except RuntimeError as error:
            refused = _refusal(error)
            if refused is None:
                raise
        note, message = refused
        if note["kind"] not in _ASKED_ABOUT or checks == _HOLDS_PER_CALL:
            raise _stop(note, message)
        _let_through(note, message)
        checks += 1


def _batch(commands: list[dict[str, object]]) -> None:
    """Send commands as one Gaia.batch on the attached page; raise at the first one stopped or held by a dialog.

    One held for a check is judged, and the batch goes on from it: what came before already ran.
    """
    _acted.add(True)
    checked = -1
    done = 0
    while done < len(commands):
        replies = cast(
            "list[_Reply]", _harness.cdp(_wire.BATCH_METHOD, commands=commands[done:])["replies"]
        )
        done += len(replies)
        last = replies[-1]
        if "dialog" in last:
            dialog = last["dialog"]
            raise DialogOpen(
                f"A JavaScript {dialog['type'] or 'dialog'} is open ({dialog['message'][:200]!r}): the "
                "page is frozen until it is handled. Accept or dismiss it: "
                'cdp("Page.handleJavaScriptDialog", accept=True) (or accept=False).'
            )
        if "error" not in last:
            continue
        done -= 1
        refused = _refusal(last["error"])
        if refused is None:
            raise RuntimeError(last["error"])
        if refused[0]["kind"] not in _ASKED_ABOUT or checked == done:
            raise _stop(*refused)
        _let_through(*refused)
        checked = done


def _key(key: str, modifiers: int = 0) -> list[dict[str, object]]:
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
    return [{"method": _wire.KEY_METHOD, "params": params} for params in events]


def _select_all() -> list[dict[str, object]]:
    keys: dict[str, object] = {
        "key": "a",
        "code": "KeyA",
        "modifiers": _harness._select_all_modifier(),
    }
    keys["windowsVirtualKeyCode"] = 65
    return [
        {
            "method": _wire.KEY_METHOD,
            "params": keys | {"type": "rawKeyDown", "commands": ["SelectAll"]},
        },
        {"method": _wire.KEY_METHOD, "params": keys | {"type": "keyUp"}},
    ]


def _object_id(selector: str) -> str | None:
    """The element a selector finds, as a remote object id; None when nothing matches."""
    found = _harness.cdp(
        _wire.EVALUATE_METHOD, expression=f"document.querySelector({json.dumps(selector)})"
    )["result"]
    return cast("str | None", found.get("objectId"))


def cdp(method: str, session_id: str | None = None, **params: object) -> object:
    """Raw CDP; a command the gate holds is judged by GAIA and sent once more if allowed."""
    return _checked(lambda: _stock_cdp(method, session_id=session_id, **params))


def _retype(focus: dict[str, object], text: str, clear_first: bool = True) -> None:
    """Focus a field, clear it and type text as real key events, in one round trip."""
    commands: list[dict[str, object]] = [{"method": _wire.FOCUS_METHOD, "params": focus}]
    if clear_first:
        commands += [*_select_all(), *_key("Backspace")]
    for char in text:
        commands += _key(char)
    _batch(commands)


def fill_input(selector: str, text: str, clear_first: bool = True, timeout: float = 0.0) -> None:
    """Focus the field, clear it and type text as real key events, in one round trip."""
    if timeout > 0 and not _harness.wait_for_element(selector, timeout=timeout):
        raise RuntimeError(f"fill_input: element not found: {selector!r}")
    object_id = _object_id(selector)
    if object_id is None:
        raise RuntimeError(f"fill_input: element not found: {selector!r}")
    _retype({"objectId": object_id}, text, clear_first)


def press_key(key: str, modifiers: int = 0) -> None:
    """Press one key (Enter, Tab, a character), its events in one round trip."""
    _batch(_key(key, modifiers))


def click_at_xy(x: float, y: float, button: str = "left", clicks: int = 1) -> None:
    """Press and release the mouse at (x, y), in one round trip."""
    mouse = {"x": x, "y": y, "button": button, "clickCount": clicks}
    _batch(
        [
            {"method": _wire.MOUSE_METHOD, "params": mouse | {"type": "mousePressed"}},
            {"method": _wire.MOUSE_METHOD, "params": mouse | {"type": "mouseReleased"}},
        ]
    )


def type_text(text: str) -> None:
    """Insert text into the focused field."""
    _batch([{"method": _wire.INSERT_TEXT_METHOD, "params": {"text": text}}])


def _object_of(number: int) -> str:
    """Return the listed element number as a remote object id."""
    try:
        found = cast(
            "dict[str, dict[str, str]]", _stock_cdp("DOM.resolveNode", backendNodeId=number)
        )
    except RuntimeError as error:
        raise RuntimeError(f"[{number}] is not on the page any more: look() again") from error
    return found["object"]["objectId"]


def _ask_object(function: str, target: str, *arguments: dict[str, object]) -> object:
    """Run a function on a remote object and return what it says."""
    reply = cast(
        "dict[str, dict[str, object]]",
        cdp(
            _wire.CALL_FUNCTION_METHOD,
            functionDeclaration=function,
            objectId=target,
            arguments=list(arguments),
            returnByValue=True,
        ),
    )
    return reply["result"].get("value")


def _ask_node(function: str, number: int, argument: dict[str, object]) -> object:
    """Run a function on the listed element number and return what it says."""
    return _ask_object(function, _object_of(number), argument)


def _point_of(number: int) -> tuple[float, float]:
    """Scroll the listed element number into view and return its centre; raise, naming what covers it, when a press would miss it."""
    target = _object_of(number)
    _stock_cdp("DOM.scrollIntoViewIfNeeded", objectId=target)
    try:
        box = cast(
            "dict[str, dict[str, list[float]]]", _stock_cdp("DOM.getBoxModel", objectId=target)
        )
    except RuntimeError as error:
        raise RuntimeError(f"[{number}] is not shown on the page: look() again") from error
    quad = box["model"]["content"]
    x, y = sum(quad[0::2]) / 4, sum(quad[1::2]) / 4
    shown = cast("dict[str, dict[str, float]]", _stock_cdp("Page.getLayoutMetrics"))[
        "cssVisualViewport"
    ]
    # This hit test takes document coordinates, the box and the press the viewport's.
    hit = cast(
        "dict[str, int]",
        _stock_cdp("DOM.getNodeForLocation", x=int(x + shown["pageX"]), y=int(y + shown["pageY"])),
    )["backendNodeId"]
    if not _ask_node(_REACHES, number, {"objectId": _object_of(hit)}):
        over = cast("dict[str, str]", _stock_cdp("DOM.getOuterHTML", backendNodeId=hit))[
            "outerHTML"
        ]
        raise RuntimeError(f"[{number}] is covered by {over[:160]!r}: nothing was pressed")
    return x, y


def look(max_chars: int = _page_list.LIST_MAX_CHARS) -> None:
    """Print the page as a numbered list, in page order."""
    _acted.clear()
    print(_pages.look(max_chars))


def click(number: int) -> None:
    """Press the listed element number, where it is on the page now."""
    click_at_xy(*_point_of(number))


def fill(number: int, text: str, enter: bool = False) -> None:
    """Replace what the listed field number holds with text; a select takes an option's name, a date YYYY-MM-DD."""
    if _pages.last.get(number, ("", ""))[0] in _PICKED_ROLES:
        _acted.add(True)
        picked = _ask_node(_wire.PICK_VALUE_FUNCTION, number, {"value": text})
        if picked is not True:
            raise RuntimeError(f"[{number}] does not take {text!r}. It takes: {picked}")
    else:
        _retype({"objectId": _object_of(number)}, text)
    if enter:
        press_key("Enter")


def attach(number: int, path: str) -> str:
    """Put the file at path in the file field listed as number, or in the one its upload button stands for.

    The user is asked first: a site may upload the file as soon as it is there.
    """
    _attached[:] = [path]
    file = Path(path).expanduser()
    if file.stat().st_size > _wire.ATTACH_MAX_BYTES:
        raise RuntimeError(f"{file.name} is over {_wire.ATTACH_MAX_BYTES // 1_000_000} MB")
    field = cast(
        "dict[str, dict[str, str]]",
        cdp(
            _wire.CALL_FUNCTION_METHOD,
            functionDeclaration=_FILE_FIELD,
            objectId=_object_of(number),
        ),
    )["result"].get("objectId")
    if field is None:
        raise RuntimeError(f"[{number}] stands for no one file field: give the field's own number")
    kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    wanted = _ask_object(_REFUSES_FILE, field, {"value": file.name}, {"value": kind})
    if wanted is not None:
        raise RuntimeError(f"[{number}] does not take {file.name}. It takes: {wanted}")
    _acted.add(True)
    with file.open("rb") as parts:
        while part := parts.read(_wire.FILE_PART_BYTES):
            cdp(_wire.FILE_PART_METHOD, data=base64.b64encode(part).decode())
    cdp(_wire.ATTACH_FILE_METHOD, objectId=field, name=file.name)
    return f"attached {file.name}"


def goto_url(url: str) -> object:
    """Open url in the attached tab and return once it shows what it holds."""
    _acted.add(True)
    reply = _stock_goto_url(url)
    _pages.await_opened()
    return reply


def new_tab(url: str = "about:blank") -> object:
    """Open url in a new tab, attach to it and return once it shows what it holds."""
    _acted.add(True)
    tab = _stock_new_tab(url)
    _pages.await_opened()
    return tab


def _downloads() -> list[_wire.SavedDownload]:
    reply = cast("dict[str, list[_wire.SavedDownload]]", cdp(_wire.DOWNLOADS_METHOD))
    return reply["downloads"]


def save_download(folder: str) -> str:
    """Write the newest file the page downloaded into folder, made when it is not there; wait for one still coming."""
    into = Path(folder).expanduser()
    if not into.is_absolute():
        raise RuntimeError("give the full path: a relative one lands where nobody looks")
    deadline = time.monotonic() + _DOWNLOAD_WAIT_SECONDS
    found = _downloads()
    while time.monotonic() < deadline and (
        not found or found[-1]["state"] == _wire.DownloadState.RUNNING
    ):
        time.sleep(_DOWNLOAD_POLL_SECONDS)
        found = _downloads()
    if not found:
        raise RuntimeError("the page has downloaded nothing: press what downloads the file first")
    newest = found[-1]
    if newest["state"] != _wire.DownloadState.COMPLETED:
        raise RuntimeError(f"{newest['name']} did not finish downloading: {newest['state']}")
    into.mkdir(parents=True, exist_ok=True)
    target = into / Path(newest["name"]).name
    with target.open("wb") as file:
        while part := _download_part(newest["id"], file.tell()):
            file.write(part)
    return f"saved {newest['name']} ({newest['size']} bytes) to {target}"


def _download_part(download: str, offset: int) -> bytes:
    reply = cast("dict[str, str]", cdp(_wire.DOWNLOAD_PART_METHOD, id=download, offset=offset))
    return base64.b64decode(reply["data"])


def gaia_take_step(action: str, number: int | None, code: str) -> None:
    """Take the one step the user approved, as the host kept it; its own confirm is part of what they approved."""
    _acted.add(True)
    try:
        if action == _wire.StepAction.CODE:
            cdp(_wire.EVALUATE_METHOD, expression=code, awaitPromise=True, returnByValue=True)
        elif action == _wire.StepAction.DIALOG:
            cdp(_wire.DIALOG_METHOD, accept=True)
        elif number is None:
            raise RuntimeError(f"{action} needs the element it was on")
        elif action == _wire.StepAction.CLICK:
            click(number)
        elif action == _wire.StepAction.ATTACH:
            if not _attached:
                raise RuntimeError("the file is not held any more: attach it again")
            attach(number, _attached[0])
        else:
            key = "Enter" if action == _wire.StepAction.ENTER else " "
            _batch(
                [
                    {"method": _wire.FOCUS_METHOD, "params": {"objectId": _object_of(number)}},
                    *_key(key),
                ]
            )
    except DialogOpen:
        cdp(_wire.DIALOG_METHOD, accept=True)


def gaia_press_named(name: str) -> None:
    """Press the one control of this name: the page was drawn anew since the step was approved."""
    _pages.look()
    wanted = " ".join(name.split()).casefold()
    found = [
        number
        for number, (role, said) in _pages.last.items()
        if role in _PRESSED_ROLES and " ".join(said.split()).casefold() == wanted
    ]
    if len(found) != 1:
        raise RuntimeError(f"{len(found)} controls are named {name!r} on this page")
    click(found[0])


def gaia_after_cell() -> None:
    """Print what the cell's actions did to the page; nothing when it only read, or looked after them."""
    if not _acted:
        return
    _acted.clear()
    print(_pages.changes())
    for download in _downloads():
        if download["id"] not in _said_downloads:
            _said_downloads.add(download["id"])
            print(f"[download] {download['name']}: save_download(folder) takes it")


def gaia_type_secret(name: str, field: str | int | None = None) -> str:
    """Type the user's secret name into the field (its number or selector) or the focused one; GAIA types it, never this cell."""
    if isinstance(field, int):
        _batch([{"method": _wire.FOCUS_METHOD, "params": {"objectId": _object_of(field)}}])
    elif field is not None:
        object_id = _object_id(field)
        if object_id is None:
            raise RuntimeError(f"type_secret: element not found: {field!r}")
        _batch([{"method": _wire.FOCUS_METHOD, "params": {"objectId": object_id}}])
    question = _wire.TypeSecretQuestion(type=_wire.Question.TYPE_SECRET, name=name)
    answer = cast("dict[str, str]", _ask(question))
    if "error" in answer:
        raise RuntimeError(f"type_secret({name!r}): {answer['error']}")
    return f"typed {name} on {answer['typed']}"


#: The harness's own cdp(): every helper (js, page_info, wait_for_load) sends through it.
_stock_cdp = _harness.cdp
_stock_goto_url = _harness.goto_url
_stock_new_tab = _harness.new_tab
#: Holds something once this cell has acted on the page since it last looked.
_acted: set[bool] = set()
#: The path the last attach was given, for the approval that lets it through.
_attached: list[str] = []
#: The list's reads go past _checked: one the gate holds is left out of the list, never judged.
_pages = _page_list.PageList(_stock_cdp)
