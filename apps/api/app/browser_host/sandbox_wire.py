"""The words the user's sandbox, the host's CDP gate and the API share about a browser cell.

The API ships this file into the sandbox beside the runner (sandbox_runner._install), so
the runner, its REPL helpers and GAIA read one vocabulary. It imports only the standard
library: the sandbox has neither GAIA nor its dependencies.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, TypedDict, final


class RefusalKind(StrEnum):
    """Why the gate stopped a command."""

    #: Page JavaScript with a side effect, or a press nothing plain settles: GAIA judges it.
    NEEDS_CHECK = "needs_check"
    #: A final step (submit, send, pay, agree, delete): the user approves it.
    NEEDS_APPROVAL = "needs_approval"
    #: A step only the user may take: never permitted.
    USER_ONLY = "user_only"
    #: A command the sandbox may never send.
    FORBIDDEN = "forbidden"


class StepAction(StrEnum):
    """An action the gate can stop that GAIA can take again once the user approves it."""

    CLICK = "click"
    ENTER = "enter"
    SPACE = "space"
    #: Answering OK to a dialog.
    DIALOG = "dialog"
    #: One piece of page JavaScript.
    CODE = "code"
    #: One file put in one file field.
    ATTACH = "attach"


class RunnerOp(StrEnum):
    """What a client of the serving runner sends it: a cell to run, or a running cell's question."""

    CELL = "cell"
    ASK = "ask"


class Question(StrEnum):
    """What a running cell asks: the API answers the first two, the runner keeps the third."""

    CHECK = "check"
    TYPE_SECRET = "type_secret"  # nosec B105 -- a question name, not a credential
    #: A step the gate stopped, kept for the cell's result.
    REFUSED = "refused"


class RefusalNote(TypedDict):
    """A command the gate stopped, as its refused reply carries it and the sandbox relays it."""

    refusal_id: str
    kind: RefusalKind
    summary: str


class DownloadState(StrEnum):
    """How a page's download stands: Chrome's own word for it, or why the host stopped it."""

    RUNNING = "inProgress"
    COMPLETED = "completed"
    CANCELED = "canceled"
    TOO_LARGE = "tooLarge"
    TOO_MANY = "tooMany"


class SavedDownload(TypedDict):
    """A file the session's pages downloaded, under the name the site gave it."""

    id: str
    name: str
    size: int
    state: DownloadState


class CheckQuestion(TypedDict):
    """Judge the step the gate held under refusal_id."""

    type: Literal[Question.CHECK]
    refusal_id: str


class TypeSecretQuestion(TypedDict):
    """Type the user's secret name into the focused field."""

    type: Literal[Question.TYPE_SECRET]
    name: str


class RefusedQuestion(TypedDict):
    """A step the gate stopped, told to the runner for the cell's result."""

    type: Literal[Question.REFUSED]
    refusal: RefusalNote


class CheckAnswer(TypedDict):
    """Whether a held step may go through; GAIA records a step it may not on the host."""

    permitted: bool


class TypedAnswer(TypedDict):
    """The page host the secret was typed on."""

    typed: str


class AnswerError(TypedDict):
    """Why a question could not be answered."""

    error: str


#: What GAIA answers a cell's question with: one JSON line back to the cell.
Answer = CheckAnswer | TypedAnswer | AnswerError


#: A question the API answers for a running cell.
Asked = CheckQuestion | TypeSecretQuestion


class CellRequest(TypedDict):
    """One cell the API sends: its code, and how long it may run."""

    code: str
    timeout: float


class CellOp(CellRequest):
    op: Literal[RunnerOp.CELL]


class AskOp(TypedDict):
    op: Literal[RunnerOp.ASK]
    ask: CheckQuestion | TypeSecretQuestion | RefusedQuestion


@final
class ReadyLine(TypedDict):
    """The runner serves its session."""

    ready: Literal[True]


@final
class AskLine(TypedDict):
    ask: Asked


@final
class ResultLine(TypedDict):
    """What the cell did: browser-use's open REPL result, plus the page and any refusal."""

    result: dict[str, object]


@final
class DownLine(TypedDict):
    """No runner serves the session: the API starts one and sends the cell again."""

    down: Literal[True]


#: One JSON line a cell's command prints for the API.
RunnerOutput = ReadyLine | AskLine | ResultLine | DownLine


class Tab(TypedDict):
    id: str
    url: str
    title: str


class Page(TypedDict):
    """The page after a cell: the tab it drives and every tab open."""

    attached: Tab | None
    tabs: list[Tab]
    #: Why the page could not be read after the cell (the tab closed, the route dropped).
    unread: str | None


#: The key of a refused command's CDP error data that holds its RefusalNote.
REFUSAL_KEY = "gaia_refusal"
#: GAIA's own CDP method: input commands run in order on the host, one round trip.
BATCH_METHOD = "Gaia.batch"
#: GAIA's own CDP methods for a file: its bytes as base64 parts kept on the host, then the field they go in.
FILE_PART_METHOD = "Gaia.filePart"
ATTACH_FILE_METHOD = "Gaia.attachFile"
#: GAIA's own CDP methods for the files pages download: the session's list, and one file in parts.
DOWNLOADS_METHOD = "Gaia.downloads"
DOWNLOAD_PART_METHOD = "Gaia.downloadPart"
#: The commands the sandbox's helpers send, which the gate inspects before they reach the page.
MOUSE_METHOD = "Input.dispatchMouseEvent"
#: The mouse event type that begins a click: the one the gate checks and the live view counts.
MOUSE_PRESSED = "mousePressed"
KEY_METHOD = "Input.dispatchKeyEvent"
INSERT_TEXT_METHOD = "Input.insertText"
FOCUS_METHOD = "DOM.focus"
DIALOG_METHOD = "Page.handleJavaScriptDialog"
EVALUATE_METHOD = "Runtime.evaluate"
CALL_FUNCTION_METHOD = "Runtime.callFunctionOn"
#: The CDP methods that run page JavaScript: the gate may hold one for GAIA to check.
PAGE_JS_METHODS = frozenset({EVALUATE_METHOD, CALL_FUNCTION_METHOD})
#: Sets a control keys cannot: a select by its option's name, a date or a slider by its value. The gate
#: knows this exact text and runs it unchecked, so it must refuse every other element. True, or what it takes.
PICK_VALUE_FUNCTION = """function(wanted) {
  const type = this.tagName === 'INPUT' ? this.type : '';
  const picks = ['date', 'time', 'datetime-local', 'month', 'week', 'color', 'range'].includes(type);
  if (this.tagName !== 'SELECT' && !picks) throw Error('not a control with a value to pick');
  if (this.disabled) throw Error('disabled');
  if (picks) {
    const before = this.value;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(this, wanted);
    if (!this.value && wanted) {
      this.value = before;
      return {date: ['YYYY-MM-DD'], time: ['HH:MM'], 'datetime-local': ['YYYY-MM-DDTHH:MM'],
        month: ['YYYY-MM'], week: ['YYYY-Www']}[type] || [type];
    }
  } else {
    const name = o => o.label.trim();
    const options = [...this.options].filter(o => !o.disabled);
    const option = options.find(o => name(o) === wanted) || options.find(o => o.value === wanted) ||
      options.find(o => name(o).toLowerCase() === wanted.trim().toLowerCase());
    if (!option) return options.map(name).slice(0, 60);
    this.value = option.value;
  }
  for (const event of ['input', 'change']) this.dispatchEvent(new Event(event, {bubbles: true}));
  return true;
}"""
#: How the sandbox reads whether the page has settled. A site that wraps its own DOM functions makes V8
#: call this read a side effect, so the gate knows this exact text and runs it unchecked: it may only
#: ever answer with the address, the title and sizes, never what a field or the page says.
PAGE_STATE_SCRIPT = (
    "JSON.stringify([location.href, document.title, document.readyState, "
    "document.body ? document.body.innerText.trim().length : 0, "
    "document.querySelectorAll('a,button,input,select,textarea').length])"
)
#: The largest file a cell attaches: the host holds it in memory until it is in its field.
ATTACH_MAX_BYTES = 10_000_000
#: The bytes one part carries: a multiple of 3, and as base64 inside browser-harness's 64 KiB request.
FILE_PART_BYTES = 45_000
#: How a cell names the stopped step the executor asks the user about.
SUBMIT_CALL = "browser_submit(refusal_id={refusal_id!r}{browser})"
