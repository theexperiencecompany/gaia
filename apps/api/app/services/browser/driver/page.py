"""PageDriver: one live browser's Browser-Use session, driven in GAIA's own shapes.

The rest of the browser package works on PageElement, PageRead and ActionOutcome.
Browser-Use's BrowserSession (as GaiaBrowserSession), its DOM serializer and
selector map, and its action registry do the work underneath; Jev drives the
same session through the driver's CdpTab. Pinned to browser-use==0.11.13.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import hashlib
import shutil
import tempfile
from urllib.parse import urlsplit

from browser_use.browser.events import BrowserConnectedEvent
from browser_use.browser.session import CDPSession
from browser_use.browser.views import BrowserStateSummary
from browser_use.dom.views import EnhancedDOMTreeNode
from browser_use.filesystem.file_system import FileSystem
from browser_use.tools.service import Tools
from cdp_use.cdp.dom.commands import DescribeNodeReturns, ResolveNodeReturns
from cdp_use.cdp.dom.types import Node as DomNode
from cdp_use.cdp.page.commands import (
    CaptureScreenshotParameters,
    CaptureScreenshotReturns,
    GetLayoutMetricsReturns,
)
from cdp_use.cdp.page.types import VisualViewport
from cdp_use.cdp.runtime.commands import CallFunctionOnReturns
from cdp_use.cdp.runtime.types import RemoteObject
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.config.settings import settings
from app.constants.browser import (
    BROWSER_SHOT_QUALITY,
    BROWSER_SHOT_WIDTH,
    PRIVATE_HOST_REFUSED,
    BrowserEngine,
)
from app.constants.log_tags import LogTag
from app.services.browser.driver.chat_model import MeteredChatModel
from app.services.browser.driver.secret_guard import (
    SensitiveData,
    focused_url,
    secret_refusal,
)
from app.services.browser.driver.session import GaiaBrowserSession
from app.services.browser.driver.stalled_loads import StalledLoads
from app.services.browser.driver.tab import CdpTab
from app.services.browser.driver.vocabulary import (
    BrowserUseAction,
    BrowserUseCall,
    extract_call,
    step_call,
)
from app.services.browser.exceptions import BrowserAutomationError
from app.services.browser.steps import BrowserStep, Navigate, PageContext
from app.utils.url_safety import http_origin, private_address_of
from shared.py.wide_events import log

# A field's label names it (aria-label, <label>, placeholder), never what was typed in it.
# A form reports its controls, frames, default button (what Enter presses) and toggles' texts;
# method is a link's non-GET verb (Rails' data-method, htmx's hx-post and kin).
FACTS = """const facts = (e, withDefault = true) => {
  if (!e || e.nodeType !== 1) return null;
  const text = el => ((el && (el.innerText || el.textContent)) || '').trim();
  const attr = (el, name) => (el.getAttribute(name) || '').trim();
  const toggleTexts = el => [el.getAttribute('aria-label'), ...[...(el.labels || [])].map(text),
    text(el.closest('label'))].filter(Boolean);
  const tag = e.tagName.toLowerCase();
  const type = attr(e, 'type').toLowerCase();
  const control = tag === 'button' ||
    (tag === 'input' && ['submit', 'image', 'button', 'reset'].includes(type));
  const field = !control && (['input', 'textarea', 'select'].includes(tag) || e.isContentEditable);
  const named = field
    ? [...(e.labels || [])].map(text).join(' ') || attr(e, 'placeholder') || attr(e, 'aria-placeholder')
    : text(e) || (tag === 'input' ? e.value : '');
  const verb = attr(e, 'data-method') ||
    ['post', 'put', 'patch', 'delete'].find(v => e.hasAttribute('hx-' + v)) || '';
  const form = e.form || e.closest('form');
  const button = form && withDefault && form.querySelector(
    'button[type=submit], button:not([type]), input[type=submit], input[type=image]');
  return {
    tag,
    input_type: type,
    role: attr(e, 'role').toLowerCase(),
    label: (attr(e, 'aria-label') || named || attr(e, 'title')).trim(),
    toggle_texts: toggleTexts(e),
    editable: !!e.isContentEditable,
    method: verb.toLowerCase(),
    document_url: e.ownerDocument.URL,
    frame_src: ['iframe', 'frame'].includes(tag) ? attr(e, 'src') : '',
    ancestry: (() => {
      const marks = [];
      for (let a = e, depth = 0; a && a.nodeType === 1 && depth < 8; a = a.parentElement, depth++) {
        marks.push(...[a.id, ...a.classList].filter(Boolean).map(m => m.toLowerCase()));
      }
      return marks;
    })(),
    error_code: text(e.ownerDocument.querySelector('.error-code, #error-code')),
    autocomplete: attr(e, 'autocomplete').toLowerCase(),
    inputmode: attr(e, 'inputmode').toLowerCase(),
    max_length: field && e.maxLength > 0 ? e.maxLength : 0,
    form: form && {
      fields: [...form.querySelectorAll('input, select, textarea')].map(f => ({
        type: f.tagName === 'INPUT' ? (attr(f, 'type').toLowerCase() || 'text') : f.tagName.toLowerCase(),
        autocomplete: attr(f, 'autocomplete').toLowerCase(),
      })),
      frames: form.querySelectorAll('iframe').length,
      default_button: facts(button, false),
      toggle_texts: [...form.querySelectorAll(
        'input[type=checkbox], input[type=radio], [role=checkbox], [role=switch], [role=radio]')]
        .flatMap(toggleTexts),
    },
  };
};"""
#: Facts of the element a CDP Runtime.callFunctionOn runs on.
_ELEMENT_FACTS_FUNCTION = f"function() {{ {FACTS} return facts(this); }}"
# The control a <label> stands for (its for= target, else the field inside it); null for anything else.
_LABEL_CONTROL_FUNCTION = (
    "function() { return this instanceof HTMLLabelElement ? this.control : null; }"
)
# The element with focus, down through open shadow roots and same-origin frames (a
# cross-origin frame has no contentDocument, so it is the frame). The body reads as null.
FOCUSED_FACTS_SCRIPT = f"""(() => {{ {FACTS}
  let e = document.activeElement;
  for (;;) {{
    const inner = e && ((e.shadowRoot && e.shadowRoot.activeElement) ||
      (e.contentDocument && e.contentDocument.activeElement));
    if (!inner || inner === e) break;
    e = inner;
  }}
  return !e || e === e.ownerDocument.body || e === e.ownerDocument.documentElement ? null : facts(e);
}})()"""
_FILES_PREFIX = "gaia-browser-"
# Every visible, enabled form control, each labelled as a person reads it.
_CONTROLS = """const shown = el => { const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0; };
  const label = el => ((el.labels && el.labels[0] && el.labels[0].innerText) ||
    el.getAttribute('aria-label') || el.placeholder || el.name || el.id || el.tagName).trim();
  const controls = () => [...document.querySelectorAll('input, select, textarea')]
    .filter(el => el.type !== 'hidden' && !el.disabled && shown(el));"""
#: The value a snapshot shows for a password field that holds one; it is never read back.
PASSWORD_SET = "(set)"  # nosec B105 -- the stand-in a snapshot shows, not a credential
# Every control holding a value or a tick.
_FIELD_VALUES_SCRIPT = f"""(() => {{
  {_CONTROLS}
  return controls()
    .map(el => {{
      const tick = el.type === 'checkbox' || el.type === 'radio';
      const value = tick ? (el.checked ? 'ticked' : '') :
        el.tagName === 'SELECT' ? (el.selectedOptions[0] ? el.selectedOptions[0].text : '') :
        (el.type === 'password' && el.value ? '{PASSWORD_SET}' : el.value);
      return {{label: label(el), value: String(value || '')}};
    }})
    .filter(field => field.value);
}})()"""
# Put recorded values back into the controls labelled the same, as typing would; return how many.
# A ticked box or radio is clicked, a select takes the option of that text, a password is skipped.
_RESTORE_FIELDS_FUNCTION = f"""(fields) => {{
  {_CONTROLS}
  const free = controls();
  let restored = 0;
  for (const field of fields) {{
    const at = free.findIndex(el => label(el) === field.label);
    if (at < 0 || field.value === '{PASSWORD_SET}') continue;
    const [el] = free.splice(at, 1);
    if (el.type === 'checkbox' || el.type === 'radio') {{
      if (!el.checked) el.click();
    }} else if (el.tagName === 'SELECT') {{
      const option = [...el.options].find(o => o.text === field.value);
      if (!option) continue;
      el.value = option.value;
    }} else {{
      const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
      Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(el, field.value);
    }}
    el.dispatchEvent(new Event('input', {{bubbles: true}}));
    el.dispatchEvent(new Event('change', {{bubbles: true}}));
    restored += 1;
  }}
  return restored;
}}"""
# Every visible field the page's own validation holds: the browser's :invalid (required,
# pattern, type) or aria-invalid, each with its label, whether it is required and empty,
# and the browser's validation message.
BLOCKING_FIELDS_SCRIPT = f"""(() => {{
  {_CONTROLS}
  return controls()
    .filter(el => (el.willValidate && !el.checkValidity()) || el.getAttribute('aria-invalid') === 'true')
    .map(el => ({{
      label: label(el),
      missing: el.required && !(el.type === 'checkbox' || el.type === 'radio' ? el.checked : el.value),
      message: el.validationMessage || '',
    }}));
}})()"""
# The page's sign-in state: its first password field, whether it is empty or marked
# invalid, and the text of any alert or error element in that field's form.
SIGN_IN_PAGE_SCRIPT = """(() => {
  const field = document.querySelector('input[type=password]');
  if (!field) return {password_field: false, password_empty: false, password_invalid: false, alert: ''};
  const scope = field.form || field.closest('main, section, div') || document.body;
  const alerts = [...scope.querySelectorAll(
    '[role=alert], [aria-live=assertive], .error, .alert, .flash, [id*=error], [class*=error]')];
  const shown = alerts.filter(a => a.getClientRects().length && (a.innerText || '').trim());
  return {
    password_field: true,
    password_empty: !field.value,
    password_invalid: field.getAttribute('aria-invalid') === 'true',
    alert: shown.map(a => a.innerText.trim()).join(' ').slice(0, 200),
  };
})()"""
# How the page's last load went: its document URL (chrome-error:// for the browser's own
# error page), that page's error code, and the main document's HTTP status (0 unsaid).
LOAD_SCRIPT = """(() => {
  const code = document.querySelector('.error-code, #error-code');
  const load = performance.getEntriesByType('navigation')[0];
  return {
    url: document.URL,
    error_code: code ? (code.innerText || code.textContent || '').trim() : '',
    status: (load && load.responseStatus) || 0,
  };
})()"""
# What the page says of itself for a step's caption (steps.PageContext): its title, visible
# headings, site name and any "Step 2 of 3" it states, read from its text, never a field's value.
PAGE_CONTEXT_SCRIPT = """(() => {
  const line = el => ((el && (el.innerText || el.textContent)) || '').replace(/\\s+/g, ' ').trim();
  const headings = [...document.querySelectorAll('h1, h2, h3, legend, [role=heading]')]
    .filter(el => el.getClientRects().length && !el.closest('[contenteditable]'))
    .map(line).filter(Boolean).slice(0, 5);
  const site = document.querySelector('meta[property="og:site_name"]');
  const text = document.body ? document.body.innerText.slice(0, 10000) : '';
  const at = text.match(/\\b(?:step|page)\\s+(\\d+)\\s*(?:of|\\/)\\s*(\\d+)\\b/i);
  return {
    title: (document.title || '').trim(),
    headings,
    site_name: site ? (site.getAttribute('content') || '').trim() : '',
    url: document.URL,
    step: at ? Number(at[1]) : 0,
    steps: at ? Number(at[2]) : 0,
  };
})()"""
#: The type attribute of a password <input>.
PASSWORD_INPUT_TYPE = "password"  # nosec B105 -- an <input> type, not a credential
#: A tab's id as the switch and close actions take it: Browser-Use's last four of the target id.
_TAB_ID_CHARS = 4


class FormField(BaseModel):
    """One control in a form, as its type ("textarea", "email", "hidden", ...) and autocomplete hint."""

    model_config = ConfigDict(frozen=True)

    type: str
    autocomplete: str


class PageForm(BaseModel):
    """The form an element belongs to: its controls, its frames (card fields) and the button Enter presses."""

    model_config = ConfigDict(frozen=True)

    fields: tuple[FormField, ...]
    frames: int
    default_button: PageElement | None
    #: The texts that may label its checkboxes and switches, as PageElement.toggle_texts reads each.
    toggle_texts: tuple[str, ...]


class BlockingField(BaseModel):
    """A field the page's own validation holds a submit on (BLOCKING_FIELDS_SCRIPT)."""

    model_config = ConfigDict(frozen=True)

    label: str
    #: Required and empty.
    missing: bool
    #: The browser's own validation message, or the page's error text beside an aria-invalid field.
    message: str


class PageLoad(BaseModel):
    """How the page's last load went, as LOAD_SCRIPT reads it."""

    model_config = ConfigDict(frozen=True)

    #: The document's URL: chrome-error:// when the browser shows its own error page.
    url: str
    #: The code the browser's error page shows (ERR_CONNECTION_REFUSED), "" elsewhere.
    error_code: str
    #: The main document's HTTP status, 0 when the page did not say.
    status: int


class SignInPage(BaseModel):
    """A page's sign-in state, as SIGN_IN_PAGE_SCRIPT reads it."""

    model_config = ConfigDict(frozen=True)

    password_field: bool
    password_empty: bool
    password_invalid: bool
    #: The text of any alert or error element in the password field's form, "" for none.
    alert: str


class PageElement(BaseModel):
    """One element as the page reads it (FACTS)."""

    model_config = ConfigDict(frozen=True)

    tag: str
    #: Lower-cased type attribute ("" when absent).
    input_type: str
    #: Lower-cased role attribute ("" when absent).
    role: str
    label: str
    #: The texts that may label a checkbox or switch: its aria-label, its <label>s.
    toggle_texts: tuple[str, ...]
    #: Whether it is contenteditable: it takes typing like a field.
    editable: bool
    #: A link's non-GET method ("post", "delete"), "" for a plain link or any other element.
    method: str
    #: The URL of the document it lives in: a frame's own, or the browser's error page (chrome-error://).
    document_url: str
    #: A frame's src, "" for any other element.
    frame_src: str
    #: The ids and class names of it and its nearest ancestors, lower-cased (a widget's container marks it).
    ancestry: tuple[str, ...]
    #: The code the browser's own error page shows (NET::ERR_CERT_AUTHORITY_INVALID), "" elsewhere.
    error_code: str
    #: Its own autocomplete hint (one-time-code, current-password, ...), lower-cased.
    autocomplete: str
    #: Its inputmode (numeric for a code field), lower-cased.
    inputmode: str
    #: A field's maxlength, 0 when it sets none.
    max_length: int
    form: PageForm | None

    @property
    def is_password(self) -> bool:
        """Whether it is a password field."""
        return self.input_type == PASSWORD_INPUT_TYPE


_PAGE_ELEMENT: TypeAdapter[PageElement | None] = TypeAdapter(PageElement | None)


@dataclass(frozen=True)
class Tab:
    tab_id: str
    url: str
    title: str


class FieldValue(BaseModel):
    """What a form control holds now: Browser-Use's element list shows a field, never what was typed in it."""

    label: str
    value: str


_FIELD_VALUES: TypeAdapter[list[FieldValue]] = TypeAdapter(list[FieldValue])
_BLOCKING_FIELDS: TypeAdapter[list[BlockingField]] = TypeAdapter(list[BlockingField])
_RESTORED: TypeAdapter[int] = TypeAdapter(int)


@dataclass(frozen=True)
class PageRead:
    """The page as one read saw it; elements is Browser-Use's numbered list."""

    url: str
    title: str
    tabs: tuple[Tab, ...]
    #: Screens of page above and below the viewport; None when the page did not say.
    screens_above: float | None
    screens_below: float | None
    elements: str
    dialogs: tuple[str, ...]
    #: Every visible control with a value or a tick, as it stands now.
    field_values: tuple[FieldValue, ...]


@dataclass(frozen=True)
class ActionOutcome:
    error: str | None
    content: str | None


def _page_read(state: BrowserStateSummary, field_values: list[FieldValue]) -> PageRead:
    info = state.page_info
    # pragma: no mutate start — a zero height reads as none either way: the lines below need it set
    height = info.viewport_height if info is not None and info.viewport_height > 0 else None
    # pragma: no mutate end
    return PageRead(
        url=state.url,
        title=state.title,
        tabs=tuple(
            Tab(tab_id=tab.target_id[-_TAB_ID_CHARS:], url=tab.url, title=tab.title)
            for tab in state.tabs
        ),
        screens_above=info.pixels_above / height if info is not None and height else None,
        screens_below=info.pixels_below / height if info is not None and height else None,
        elements=state.dom_state.llm_representation(),
        dialogs=tuple(state.closed_popup_messages),
        field_values=tuple(field_values),
    )


async def _private_refusal(url: str) -> str | None:
    """Say why url's host is not opened: it resolves to a private address no allowed origin covers."""
    if http_origin(url) in settings.BROWSER_HOST_ALLOW_PRIVATE_ORIGINS:
        return None
    host = urlsplit(url).hostname
    address = await private_address_of(host) if host else None
    return None if address is None else PRIVATE_HOST_REFUSED.format(host=host, address=address)


class PageDriver:
    """A Browser-Use session on one host context, driven by GAIA's shapes."""

    def __init__(self, session: GaiaBrowserSession, engine: BrowserEngine) -> None:
        self._session = session
        self._tools: Tools[None] = Tools()
        #: Where Browser-Use's page reads (extract) keep what they read; removed on disconnect.
        # pragma: no mutate start — Browser-Use reads create_default_files only for truth
        self._files = FileSystem(tempfile.mkdtemp(prefix=_FILES_PREFIX), create_default_files=False)
        # pragma: no mutate end
        self.stalls = StalledLoads(session)
        #: The focused tab as Jev drives it, over this session.
        self.tab = CdpTab(session, engine)

    @classmethod
    async def connect(
        cls, *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        """Attach to the host context over CDP, its load watch listening on every (re)connect."""
        driver = cls(
            GaiaBrowserSession(cdp_url=cdp_url, user_id=user_id, fortress=fortress), engine
        )
        bus = driver._session.event_bus
        bus.on(BrowserConnectedEvent, driver.stalls.attach)
        try:
            await driver._session.start()
        except BaseException:
            shutil.rmtree(driver._files.base_dir)
            raise
        return driver

    async def disconnect(self) -> None:
        """Close this connection, leaving the host context open."""
        self.stalls.close()
        shutil.rmtree(self._files.base_dir)
        await self._session.stop()

    async def read(self) -> PageRead:
        """Read the page and number its elements: later element lookups refer to this read."""
        state = await self._session.get_browser_state_summary(include_screenshot=False)
        values = _FIELD_VALUES.validate_python(await self.tab.evaluate(_FIELD_VALUES_SCRIPT))
        return _page_read(state, values)

    async def page_state(self) -> str:
        """Return the page as a state: its URL and what its fields hold, so a revisit reads the same."""
        values = _FIELD_VALUES.validate_python(await self.tab.evaluate(_FIELD_VALUES_SCRIPT))
        held = "|".join(f"{value.label}={value.value}" for value in values)
        return f"{await self.url()}#{hashlib.sha256(held.encode()).hexdigest()[:16]}"

    async def blocking_fields(self) -> list[BlockingField]:
        """Read the fields the page's own validation holds a submit on (BLOCKING_FIELDS_SCRIPT)."""
        return _BLOCKING_FIELDS.validate_python(await self.tab.evaluate(BLOCKING_FIELDS_SCRIPT))

    async def load(self) -> PageLoad:
        """Read how the page's last load went (LOAD_SCRIPT)."""
        return PageLoad.model_validate(await self.tab.evaluate(LOAD_SCRIPT))

    async def sign_in_page(self) -> SignInPage:
        """Read the page's sign-in state (SIGN_IN_PAGE_SCRIPT): its password field and any error beside it."""
        return SignInPage.model_validate(await self.tab.evaluate(SIGN_IN_PAGE_SCRIPT))

    async def element(self, index: int) -> PageElement | None:
        """Read element [index] of the latest read off the page; None when the read has no such number."""
        node = await self._session.get_element_by_index(index)
        return await self._facts(node) if node is not None else None

    async def labelled_field(self, index: int) -> int:
        """Return the number of the field a <label> [index] stands for, when the read numbered it; else index."""
        node = await self._session.get_element_by_index(index)
        if node is None:
            return index
        cdp, result = await self._call_on(node, _LABEL_CONTROL_FUNCTION, by_value=False)
        control: RemoteObject = result
        if "objectId" not in control:
            return index
        described: DescribeNodeReturns = await cdp.cdp_client.send.DOM.describeNode(
            params={"objectId": control["objectId"]}, session_id=cdp.session_id
        )
        field_node: DomNode = described["node"]
        field = field_node["backendNodeId"]
        numbered = await self._session.get_selector_map()
        return next(
            (
                number
                for number, candidate in numbered.items()
                if candidate.backend_node_id == field and candidate.target_id == node.target_id
            ),
            index,
        )

    async def elements(self) -> dict[int, PageElement]:
        """Read every numbered element of the latest read off the page, by number."""
        nodes = await self._session.get_selector_map()
        read = await asyncio.gather(*(self._facts(node) for node in nodes.values()))
        return {index: facts for index, facts in zip(nodes, read, strict=True) if facts is not None}

    async def focused_element(self) -> PageElement | None:
        """Read the element that has focus, through shadow roots and same-origin frames; None when nothing has."""
        return _PAGE_ELEMENT.validate_python(await self.tab.evaluate(FOCUSED_FACTS_SCRIPT))

    async def jev_target(self, node: int) -> PageElement | None:
        """Read the element Jev's own snapshot numbered node (window.__jevFast, jev/snapshot.js)."""
        script = f"(() => {{ {FACTS} return facts(window.__jevFast?.nodes.get({node})); }})()"
        return _PAGE_ELEMENT.validate_python(await self.tab.evaluate(script))

    async def _facts(self, node: EnhancedDOMTreeNode) -> PageElement | None:
        _, result = await self._call_on(node, _ELEMENT_FACTS_FUNCTION, by_value=True)
        facts: RemoteObject = result
        return _PAGE_ELEMENT.validate_python(facts.get("value"))

    async def _call_on(
        self, node: EnhancedDOMTreeNode, function: str, *, by_value: bool
    ) -> tuple[CDPSession, RemoteObject]:
        """Run function with node as this, in the node's own frame; return that frame's session and the result."""
        cdp = await self._session.get_or_create_cdp_session(target_id=node.target_id, focus=False)
        resolved: ResolveNodeReturns = await cdp.cdp_client.send.DOM.resolveNode(
            params={"backendNodeId": node.backend_node_id}, session_id=cdp.session_id
        )
        target: RemoteObject = resolved["object"]
        reply: CallFunctionOnReturns = await cdp.cdp_client.send.Runtime.callFunctionOn(
            params={
                "functionDeclaration": function,
                "objectId": target["objectId"],
                "returnByValue": by_value,
            },
            session_id=cdp.session_id,
        )
        return cdp, reply["result"]

    async def run_step(
        self, step: BrowserStep, sensitive_data: SensitiveData | None
    ) -> ActionOutcome:
        """Run one executor step as its Browser-Use action (vocabulary.step_call); a private page is refused unopened."""
        if isinstance(step, Navigate) and (refused := await _private_refusal(step.url)):
            return ActionOutcome(error=refused, content=None)
        return await self._act(step_call(step), sensitive_data, reader=None)

    async def extract(self, query: str, reader: MeteredChatModel) -> ActionOutcome:
        """Answer query from the page's text, read by reader."""
        return await self._act(extract_call(query), None, reader=reader)

    async def _act(
        self,
        call: BrowserUseCall,
        sensitive_data: SensitiveData | None,
        *,
        reader: MeteredChatModel | None,
    ) -> ActionOutcome:
        """Run one Browser-Use action; reader is the model a page read (extract) uses.

        Secret values reach input alone, on their own site (secret_guard); an extract's
        result carries the page's real title, which the markdown it reads lacks.
        """
        name, params = call.name, call.params
        secrets = sensitive_data or {}
        if refused := secret_refusal(name, params, secrets, focused_url(self._session)):
            return ActionOutcome(error=refused, content=None)
        model = self._tools.registry.create_action_model()
        result = await self._tools.act(
            action=model(**{name.value: dict(params)}),
            browser_session=self._session,
            page_extraction_llm=reader,
            sensitive_data=secrets if name == BrowserUseAction.INPUT else None,
            file_system=self._files,
        )
        content = result.extracted_content
        # Asked for the title, extract said "Not available".
        if name == BrowserUseAction.EXTRACT and not result.error and content:
            if title := await self._session.document_title():
                content = f"<page_title>\n{title}\n</page_title>\n{content}"
        return ActionOutcome(error=result.error, content=content)

    async def url(self) -> str:
        return await self._session.get_current_page_url()

    def focused_tab(self) -> str | None:
        return self._session.agent_focus_target_id

    async def page_context(self) -> PageContext:
        """Read what the page says of itself (PAGE_CONTEXT_SCRIPT); an empty context when it does not answer."""
        try:
            read = await self.tab.evaluate(PAGE_CONTEXT_SCRIPT)
        except BrowserAutomationError as exc:
            # A page navigating away answers no read; the caption then names no page.
            log.warning(f"{LogTag.BROWSER} Page context not read", error_type=type(exc).__name__)
            return PageContext()
        return PageContext.model_validate(read)

    async def restore_fields(self, fields: list[FieldValue]) -> int:
        """Put recorded field values back on this page by their labels, as typing would; return how many landed."""
        landed = await self.tab.evaluate(
            f"({_RESTORE_FIELDS_FUNCTION})({_FIELD_VALUES.dump_json(fields).decode()})"
        )
        return _RESTORED.validate_python(landed)

    async def photograph(self) -> bytes:
        """Capture the visible page scaled to the step-photo width, as JPEG."""
        cdp = await self._session.get_or_create_cdp_session(focus=False)
        metrics: GetLayoutMetricsReturns = await cdp.cdp_client.send.Page.getLayoutMetrics(
            session_id=cdp.session_id
        )
        viewport: VisualViewport = metrics["cssVisualViewport"]
        params: CaptureScreenshotParameters = {
            "format": "jpeg",
            "quality": BROWSER_SHOT_QUALITY,
            "clip": {
                "x": viewport["pageX"],
                "y": viewport["pageY"],
                "width": viewport["clientWidth"],
                "height": viewport["clientHeight"],
                "scale": BROWSER_SHOT_WIDTH / max(viewport["clientWidth"], 1),
            },
        }
        reply: CaptureScreenshotReturns = await cdp.cdp_client.send.Page.captureScreenshot(
            params=params, session_id=cdp.session_id
        )
        return base64.b64decode(reply["data"])
