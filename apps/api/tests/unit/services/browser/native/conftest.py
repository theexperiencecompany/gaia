"""The native browser's seams, shared by its tests: real Browser-Use DOM nodes, a scripted page driver and a NativeBrowser on it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from browser_use.dom.views import EnhancedAXNode, EnhancedDOMTreeNode, NodeType

from app.constants.browser import BrowserEngine
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.native.driver import (
    ActionOutcome,
    PageDriver,
    PageElement,
    PageRead,
)
from app.services.browser.native.live import BrowserOwner, NativeBrowser
from app.services.browser.native.store import NativeBrowserRecord
from app.services.browser.session import BrowserHostSession

_next_id = iter(range(1, 100_000))


def node(
    tag: str,
    attrs: dict[str, str] | None = None,
    children: list[EnhancedDOMTreeNode] | None = None,
    ax_name: str | None = None,
) -> EnhancedDOMTreeNode:
    node_id = next(_next_id)
    built = EnhancedDOMTreeNode(
        node_id=node_id,
        backend_node_id=node_id,
        node_type=NodeType.ELEMENT_NODE,
        node_name=tag.upper(),
        node_value="",
        attributes=attrs or {},
        is_scrollable=None,
        is_visible=True,
        absolute_position=None,
        target_id="target",
        frame_id=None,
        session_id=None,
        content_document=None,
        shadow_root_type=None,
        shadow_roots=None,
        parent_node=None,
        children_nodes=children or [],
        ax_node=None
        if ax_name is None
        else EnhancedAXNode(
            ax_node_id=str(node_id),
            ignored=False,
            role=None,
            name=ax_name,
            description=None,
            properties=None,
            child_ids=None,
        ),
        snapshot_node=None,
    )
    for child in built.children_nodes or []:
        child.parent_node = built
    return built


def text(value: str) -> EnhancedDOMTreeNode:
    built = node("#text")
    built.node_type = NodeType.TEXT_NODE
    built.node_value = value
    return built


def button(label: str, attrs: dict[str, str] | None = None) -> EnhancedDOMTreeNode:
    return node("button", attrs, [text(label)])


def form(control: EnhancedDOMTreeNode, fields: list[EnhancedDOMTreeNode]) -> EnhancedDOMTreeNode:
    """Put control at the end of a form holding fields, and return control."""
    node("form", None, [*fields, control])
    return control


def fields(count: int) -> list[EnhancedDOMTreeNode]:
    return [node("input", {"type": "text"}) for _ in range(count)]


def element(
    label: str = "Name",
    *,
    tag: str = "input",
    input_type: str = "text",
    in_form: bool = False,
    substantial_form: bool = False,
) -> PageElement:
    return PageElement(
        tag=tag,
        input_type=input_type,
        role="",
        label=label,
        toggle_texts=(),
        in_form=in_form,
        substantial_form=substantial_form,
    )


#: A page as one read saw it; tests vary it with dataclasses.replace.
PAGE = PageRead(
    url="https://shop.test/cart",
    title="Cart",
    tabs=(),
    screens_above=None,
    screens_below=None,
    elements="[1]<button>Pay</button>",
    dialogs=(),
    field_values=(),
)


class FakeDriver:
    """The page as a Browser-Use session would answer: elements by number, scripted outcomes and navigations.

    An action named in moves takes the page to that URL, one named in switches focuses
    that tab; one named in outcomes
    answers with that outcome; photo is the capture bytes, or the error a capture raises.
    """

    def __init__(
        self,
        elements: Mapping[int, PageElement] | None = None,
        *,
        url: str = "https://shop.test/cart",
        page: PageRead | None = None,
    ) -> None:
        self.elements = dict(elements or {})
        self.current_url = url
        self.tab = "AB12"
        self.page = page or PAGE
        self.outcomes: dict[str, ActionOutcome] = {}
        self.moves: dict[str, str] = {}
        self.switches: dict[str, str] = {}
        self.evaluated: object = None
        self.expressions: list[str] = []
        self.photo: bytes | Exception = b"jpeg"
        self.acted: list[tuple[str, dict[str, object], object]] = []
        self.readers: list[object] = []
        self.disconnected = False

    async def element(self, index: int) -> PageElement | None:
        return self.elements.get(index)

    async def act(
        self,
        name: str,
        params: Mapping[str, object],
        sensitive_data: object,
        *,
        reader: object = None,
    ) -> ActionOutcome:
        self.acted.append((name, dict(params), sensitive_data))
        self.readers.append(reader)
        if name in self.moves:
            self.current_url = self.moves[name]
        self.tab = self.switches.get(name, self.tab)
        return self.outcomes.get(name, ActionOutcome(error=None, content=None))

    async def url(self) -> str:
        return self.current_url

    def focused_tab(self) -> str | None:
        return self.tab

    async def title(self) -> str | None:
        return "Cart"

    async def evaluate(self, expression: str) -> object:
        self.expressions.append(expression)
        return self.evaluated

    async def photograph(self) -> bytes:
        if isinstance(self.photo, Exception):
            raise self.photo
        return self.photo

    async def read(self) -> PageRead:
        return self.page

    async def disconnect(self) -> None:
        self.disconnected = True


def host_session(session_id: str = "s1") -> BrowserHostSession:
    return BrowserHostSession(
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        fortress=False,
        start_domain="shop.test",
    )


def record(session_id: str = "s1", user_id: str = "u1") -> NativeBrowserRecord:
    return NativeBrowserRecord(
        user_id=user_id,
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        fortress=False,
        start_domain="shop.test",
        opened_at=0.0,
    )


def native_browser(
    driver: FakeDriver | None = None,
    *,
    owner: BrowserOwner | None = None,
    secrets: RunSecrets | None = None,
) -> NativeBrowser:
    return NativeBrowser(
        owner=owner or BrowserOwner(user_id="u1", conversation_id="c1"),
        host=host_session(),
        record=record(),
        driver=cast(PageDriver, driver or FakeDriver()),
        secrets=secrets or RunSecrets({}),
    )
