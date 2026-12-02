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

from browser_use.browser.events import BrowserConnectedEvent, NavigationCompleteEvent
from browser_use.browser.views import BrowserStateSummary
from browser_use.dom.views import EnhancedDOMTreeNode, NodeType
from browser_use.filesystem.file_system import FileSystem
from cdp_use.cdp.page.commands import CaptureScreenshotParameters, GetLayoutMetricsReturns
from cdp_use.cdp.runtime.commands import EvaluateReturns
from cdp_use.cdp.runtime.types import RemoteObject
from pydantic import BaseModel, TypeAdapter

from app.constants.browser import BrowserEngine
from app.constants.browser_native import BROWSER_NATIVE_SHOT_QUALITY, BROWSER_NATIVE_SHOT_WIDTH
from app.patches.browser_use_run_lock_patch import isolate_run_events
from app.services.browser.browser_use_session import GaiaBrowserSession
from app.services.browser.browser_use_tools import GaiaTools, SensitiveData
from app.services.browser.jev.page import JevPage, WithholdFn
from app.services.browser.llm import MeteredChatModel
from app.services.browser.stalled_loads import StalledLoads

_FORM_TAG = "form"
_LABEL_TAG = "label"
_TEXTAREA_TAG = "textarea"
_SELECT_TAG = "select"
_INPUT_TAG = "input"
_NON_FIELD_INPUT_TYPES = frozenset({"hidden", "submit", "image", "button", "reset"})
#: A form with one of these is more than a search box.
_HEAVY_FIELD_INPUT_TYPES = frozenset({"email", "tel", "file"})
#: Up to this many fields, a form with no heavy field is a short one (a search, a code).
_SHORT_FORM_MAX_FIELDS = 3
#: Attributes worth naming an otherwise-unlabelled control by, in the order a person would
#: recognise it. `value` covers <input type="submit" value="Submit">.
_LABEL_ATTRIBUTES = ("aria-label", "value", "title", "placeholder", "alt", "name", "id")
_FILES_PREFIX = "gaia-native-browser-"
#: How much of one field's value a snapshot shows.
_FIELD_VALUE_CHARS = 80
# Every visible, enabled control holding a value or a tick, labelled as a person reads it.
_FIELD_VALUES_SCRIPT = f"""(() => {{
  const shown = el => {{ const b = el.getBoundingClientRect(); return b.width > 0 && b.height > 0; }};
  const label = el => ((el.labels && el.labels[0] && el.labels[0].innerText) ||
    el.getAttribute('aria-label') || el.placeholder || el.name || el.id || el.tagName).trim();
  return [...document.querySelectorAll('input, select, textarea')]
    .filter(el => el.type !== 'hidden' && !el.disabled && shown(el))
    .map(el => {{
      const tick = el.type === 'checkbox' || el.type === 'radio';
      const value = tick ? (el.checked ? 'ticked' : '') :
        el.tagName === 'SELECT' ? (el.selectedOptions[0] ? el.selectedOptions[0].text : '') :
        (el.type === 'password' && el.value ? '(set)' : el.value);
      return {{label: label(el), value: String(value || '').slice(0, {_FIELD_VALUE_CHARS})}};
    }})
    .filter(field => field.value);
}})()"""
#: A tab's id as the switch and close actions take it: Browser-Use's last four of the target id.
_TAB_ID_CHARS = 4


@dataclass(frozen=True)
class PageElement:
    """One numbered element of the latest snapshot, as the irreversibility rules read it."""

    tag: str
    #: Lower-cased type attribute ("" when absent).
    input_type: str
    #: Lower-cased role attribute ("" when absent).
    role: str
    label: str
    #: The texts that may label a checkbox or switch: its aria-label and name, an enclosing
    #: <label>, a sibling <label> for it.
    toggle_texts: tuple[str, ...]
    #: Whether it sits in a form, and whether that form is more than a short one (a search box).
    in_form: bool
    substantial_form: bool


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


def element_label(node: EnhancedDOMTreeNode) -> str | None:
    """Return the element's accessible name, else its visible text, else a labelling attribute, else its tag."""
    candidates = [
        node.ax_node.name if node.ax_node else None,
        node.get_meaningful_text_for_llm(),
        *(node.attributes.get(attr) for attr in _LABEL_ATTRIBUTES),
    ]
    for candidate in candidates:
        text = (candidate or "").strip()
        if text:
            return text
    return node.node_name.strip().lower() or None


def _attribute(node: EnhancedDOMTreeNode, name: str) -> str:
    return (node.attributes.get(name) or "").lower()


def _descendants(node: EnhancedDOMTreeNode) -> list[EnhancedDOMTreeNode]:
    found: list[EnhancedDOMTreeNode] = []
    for child in node.children_and_shadow_roots:
        found.append(child)
        found.extend(_descendants(child))
    return found


def _ancestor(node: EnhancedDOMTreeNode, tag: str) -> EnhancedDOMTreeNode | None:
    ancestor = node.parent_node
    while ancestor is not None and ancestor.tag_name != tag:
        ancestor = ancestor.parent_node
    return ancestor


def _is_substantial(form: EnhancedDOMTreeNode) -> bool:
    fields = 0
    for element in _descendants(form):
        if element.node_type != NodeType.ELEMENT_NODE:
            continue
        kind = _attribute(element, "type")
        is_input = element.tag_name == _INPUT_TAG
        if element.tag_name == _TEXTAREA_TAG or (is_input and kind in _HEAVY_FIELD_INPUT_TYPES):
            return True
        if element.tag_name == _SELECT_TAG or (is_input and kind not in _NON_FIELD_INPUT_TYPES):
            fields += 1
    return fields > _SHORT_FORM_MAX_FIELDS


def _toggle_texts(node: EnhancedDOMTreeNode) -> tuple[str, ...]:
    texts = [node.attributes.get("aria-label") or ""]
    if node.ax_node is not None and node.ax_node.name:
        texts.append(node.ax_node.name)
    if (label := _ancestor(node, _LABEL_TAG)) is not None:
        texts.append(label.get_all_children_text())
    if node.parent_node is not None:
        own_id = node.attributes.get("id")
        texts.extend(
            sibling.get_all_children_text()
            for sibling in node.parent_node.children_and_shadow_roots
            if sibling.tag_name == _LABEL_TAG and sibling.attributes.get("for") in (None, own_id)
        )
    return tuple(text for text in texts if text)


def page_element(node: EnhancedDOMTreeNode) -> PageElement:
    """Read the element and its page context into GAIA's shape."""
    form = _ancestor(node, _FORM_TAG)
    return PageElement(
        tag=node.tag_name,
        input_type=_attribute(node, "type"),
        role=_attribute(node, "role"),
        label=element_label(node) or "",
        toggle_texts=_toggle_texts(node),
        in_form=form is not None,
        substantial_form=form is not None and _is_substantial(form),
    )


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
        self._tools = GaiaTools(fill_required=None)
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
        bus.on(NavigationCompleteEvent, driver.stalls.on_navigation_complete)
        await driver._session.start()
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
        node = await self._session.get_element_by_index(index)
        return page_element(node) if node is not None else None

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

    async def photograph(self) -> bytes:
        """Capture the visible page scaled to the step-photo width, as JPEG."""
        cdp = await self._session.get_or_create_cdp_session(focus=False)
        metrics: GetLayoutMetricsReturns = await cdp.cdp_client.send.Page.getLayoutMetrics(
            session_id=cdp.session_id
        )
        viewport = metrics["cssVisualViewport"]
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
        reply = await cdp.cdp_client.send.Page.captureScreenshot(
            params=params, session_id=cdp.session_id
        )
        return base64.b64decode(reply["data"])

    def jev_page(self, withhold: WithholdFn) -> JevPage:
        """Return the tab as Jev observes and drives it on this connection, withhold vetting each action."""
        return JevPage(self._session, self._engine, withhold)
