"""The one adapter between the executor-native browser and Browser-Use: every browser_use import of the native path is here.

The rest of the native package works on GAIA's own shapes (PageElement,
PageRead, ActionOutcome). Browser-Use's BrowserSession (as GaiaBrowserSession),
its DOM serializer and selector map, and its action registry (as GaiaTools) do
the work underneath. Pinned to browser-use==0.11.13.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass
import shutil
import tempfile

from browser_use.browser.events import BrowserConnectedEvent
from browser_use.browser.views import BrowserStateSummary
from browser_use.filesystem.file_system import FileSystem
from cdp_use.cdp.dom.commands import ResolveNodeReturns
from cdp_use.cdp.page.commands import (
    CaptureScreenshotParameters,
    CaptureScreenshotReturns,
    GetLayoutMetricsReturns,
)
from cdp_use.cdp.page.types import VisualViewport
from cdp_use.cdp.runtime.commands import CallFunctionOnReturns, EvaluateReturns
from cdp_use.cdp.runtime.types import RemoteObject
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.constants.browser import BrowserEngine
from app.constants.browser_native import BROWSER_NATIVE_SHOT_QUALITY, BROWSER_NATIVE_SHOT_WIDTH
from app.patches.browser_use_run_lock_patch import isolate_run_events
from app.services.browser.browser_use_session import GaiaBrowserSession
from app.services.browser.browser_use_tools import GaiaTools, SensitiveData
from app.services.browser.jev.page import JevPage, WithholdFn
from app.services.browser.llm import MeteredChatModel
from app.services.browser.stalled_loads import StalledLoads

# One in-page reading of an element for a click by number, a Jev click and an Enter press.
# A form is substantial with a textarea, an email/tel/file field, or more than 3 fields.
_FACTS = """const facts = (e) => {
  if (!e) return null;
  const text = el => ((el && (el.innerText || el.textContent)) || '').trim();
  const type = (e.getAttribute('type') || '').toLowerCase();
  const form = e.form || e.closest('form');
  const fields = form ? [...form.querySelectorAll('input, select, textarea')].filter(f =>
    !['hidden', 'submit', 'image', 'button', 'reset'].includes((f.getAttribute('type') || '').toLowerCase())) : [];
  const heavy = fields.some(f => f.tagName === 'TEXTAREA' ||
    ['email', 'tel', 'file'].includes((f.getAttribute('type') || '').toLowerCase()));
  return {
    tag: e.tagName.toLowerCase(),
    input_type: type,
    role: (e.getAttribute('role') || '').toLowerCase(),
    label: (e.getAttribute('aria-label') || text(e) || e.value || e.title || '').trim(),
    toggle_texts: [e.getAttribute('aria-label'), ...[...(e.labels || [])].map(text),
      text(e.closest('label'))].filter(Boolean),
    in_form: !!form,
    substantial_form: !!form && (heavy || fields.length > 3),
  };
};"""
_ELEMENT_FACTS_FUNCTION = f"function() {{ {_FACTS} return facts(this); }}"
# Enter in a field submits its form through the form's default button; a textarea takes the newline.
_ENTER_TARGET_SCRIPT = f"""(() => {{ {_FACTS}
  const field = document.activeElement;
  if (!field || !field.form || field.tagName === 'TEXTAREA') return null;
  const button = field.form.querySelector(
    'button[type=submit], button:not([type]), input[type=submit], input[type=image]');
  return {{...facts(field), tag: 'button', input_type: 'submit', role: '', toggle_texts: [],
    label: button ? facts(button).label : ''}};
}})()"""
_FILES_PREFIX = "gaia-native-browser-"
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
#: A tab's id as the switch and close actions take it: Browser-Use's last four of the target id.
_TAB_ID_CHARS = 4


class PageElement(BaseModel):
    """One element as the irreversibility rules read it, from the page itself (_FACTS)."""

    model_config = ConfigDict(frozen=True)

    tag: str
    #: Lower-cased type attribute ("" when absent).
    input_type: str
    #: Lower-cased role attribute ("" when absent).
    role: str
    label: str
    #: The texts that may label a checkbox or switch: its aria-label, its <label>s.
    toggle_texts: tuple[str, ...]
    in_form: bool
    #: Whether its form is more than a short one (a search box, a code field).
    substantial_form: bool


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
    height = info.viewport_height if info is not None and info.viewport_height > 0 else None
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


class PageDriver:
    """A Browser-Use session on one host context, driven by GAIA's shapes."""

    def __init__(self, session: GaiaBrowserSession, engine: BrowserEngine) -> None:
        self._session = session
        self._engine = engine
        self._tools = GaiaTools()
        #: Where Browser-Use's page reads (extract) keep what they read; removed on disconnect.
        self._files = FileSystem(tempfile.mkdtemp(prefix=_FILES_PREFIX), create_default_files=False)
        self.stalls = StalledLoads(session)

    @classmethod
    async def connect(
        cls, *, cdp_url: str, user_id: str, fortress: bool, engine: BrowserEngine
    ) -> PageDriver:
        """Attach to the host context over CDP, its event buses on a lock of their own."""
        isolate_run_events()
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
        values = _FIELD_VALUES.validate_python(await self.evaluate(_FIELD_VALUES_SCRIPT))
        return _page_read(state, values)

    async def element(self, index: int) -> PageElement | None:
        """Read element [index] of the latest read off the page; None when the read has no such number."""
        node = await self._session.get_element_by_index(index)
        if node is None:
            return None
        cdp = await self._session.get_or_create_cdp_session(target_id=node.target_id, focus=False)
        resolved: ResolveNodeReturns = await cdp.cdp_client.send.DOM.resolveNode(
            params={"backendNodeId": node.backend_node_id}, session_id=cdp.session_id
        )
        target: RemoteObject = resolved["object"]
        reply: CallFunctionOnReturns = await cdp.cdp_client.send.Runtime.callFunctionOn(
            params={
                "functionDeclaration": _ELEMENT_FACTS_FUNCTION,
                "objectId": target["objectId"],
                "returnByValue": True,
            },
            session_id=cdp.session_id,
        )
        facts: RemoteObject = reply["result"]
        return _PAGE_ELEMENT.validate_python(facts.get("value"))

    async def enter_target(self) -> PageElement | None:
        """Read what Enter in the focused field would press: its form's default submit; None outside a form."""
        return _PAGE_ELEMENT.validate_python(await self.evaluate(_ENTER_TARGET_SCRIPT))

    async def jev_target(self, node: int) -> PageElement | None:
        """Read the element Jev's own snapshot numbered node."""
        # Jev's own snapshot keeps the elements it numbered in window.__jevFast.nodes (jev/snapshot.js).
        script = "(() => { " + _FACTS + f" return facts(window.__jevFast?.nodes.get({node})); }})()"
        return _PAGE_ELEMENT.validate_python(await self.evaluate(script))

    async def act(
        self,
        name: str,
        params: Mapping[str, object],
        sensitive_data: SensitiveData | None,
        *,
        reader: MeteredChatModel | None = None,
    ) -> ActionOutcome:
        """Run one Browser-Use action by its registry name; reader is the model a page read (extract) uses."""
        model = self._tools.registry.create_action_model()
        result = await self._tools.act(
            action=model(**{name: dict(params)}),
            browser_session=self._session,
            page_extraction_llm=reader,
            sensitive_data=sensitive_data,
            file_system=self._files,
        )
        return ActionOutcome(error=result.error, content=result.extracted_content)

    async def url(self) -> str:
        return await self._session.get_current_page_url()

    def focused_tab(self) -> str | None:
        return self._session.agent_focus_target_id

    async def title(self) -> str | None:
        return await self._session.document_title()

    async def evaluate(self, expression: str) -> object:
        """Return a page expression's value, by value."""
        cdp = await self._session.get_or_create_cdp_session(focus=False)
        reply: EvaluateReturns = await cdp.cdp_client.send.Runtime.evaluate(
            params={"expression": expression, "returnByValue": True}, session_id=cdp.session_id
        )
        result: RemoteObject = reply["result"]
        return result.get("value")

    async def restore_fields(self, fields: list[FieldValue]) -> int:
        """Put recorded field values back on this page by their labels, as typing would; return how many landed."""
        cdp = await self._session.get_or_create_cdp_session(focus=False)
        reply: EvaluateReturns = await cdp.cdp_client.send.Runtime.evaluate(
            params={
                "expression": f"({_RESTORE_FIELDS_FUNCTION})({_FIELD_VALUES.dump_json(fields).decode()})",
                "returnByValue": True,
            },
            session_id=cdp.session_id,
        )
        result: RemoteObject = reply["result"]
        return _RESTORED.validate_python(result.get("value"))

    async def photograph(self) -> bytes:
        """Capture the visible page scaled to the step-photo width, as JPEG."""
        cdp = await self._session.get_or_create_cdp_session(focus=False)
        metrics: GetLayoutMetricsReturns = await cdp.cdp_client.send.Page.getLayoutMetrics(
            session_id=cdp.session_id
        )
        viewport: VisualViewport = metrics["cssVisualViewport"]
        params: CaptureScreenshotParameters = {
            "format": "jpeg",
            "quality": BROWSER_NATIVE_SHOT_QUALITY,
            "clip": {
                "x": viewport["pageX"],
                "y": viewport["pageY"],
                "width": viewport["clientWidth"],
                "height": viewport["clientHeight"],
                "scale": BROWSER_NATIVE_SHOT_WIDTH / max(viewport["clientWidth"], 1),
            },
        }
        reply: CaptureScreenshotReturns = await cdp.cdp_client.send.Page.captureScreenshot(
            params=params, session_id=cdp.session_id
        )
        return base64.b64decode(reply["data"])

    def jev_page(self, withhold: WithholdFn) -> JevPage:
        """Return the tab as Jev observes and drives it on this connection, withhold vetting each action."""
        return JevPage(self._session, self._engine, withhold)
