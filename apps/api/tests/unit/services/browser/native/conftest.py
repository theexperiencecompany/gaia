"""The native browser's seams, shared by its tests: real Browser-Use DOM nodes, a scripted page driver and a NativeBrowser on it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast

from app.constants.browser import BrowserEngine
from app.services.browser.jev.page import WithholdFn
from app.services.browser.jev.secrets import RunSecrets
from app.services.browser.native.driver import (
    ActionOutcome,
    FieldValue,
    PageDriver,
    PageElement,
    PageRead,
)
from app.services.browser.native.live import BrowserOwner, NativeBrowser
from app.services.browser.native.store import NativeBrowserRecord
from app.services.browser.session import BrowserHostSession

_next_id = iter(range(1, 100_000))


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
        #: What Enter in the focused field would press; None outside a form.
        self.enter: PageElement | None = None
        self.expressions: list[str] = []
        self.photo: bytes | Exception = b"jpeg"
        self.acted: list[tuple[str, dict[str, object], object]] = []
        self.readers: list[object] = []
        self.disconnected = False
        #: The field values put back on the page, as restore_fields was given them.
        self.restored: list[FieldValue] = []
        #: Elements Jev's own snapshot numbered, by node.
        self.jev_targets: dict[int, PageElement] = {}
        #: The withhold Jev's tab was opened with; the tab itself is this driver.
        self.withhold: WithholdFn | None = None
        self.stalls: object = object()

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

    async def enter_target(self) -> PageElement | None:
        return self.enter

    async def evaluate(self, expression: str) -> object:
        self.expressions.append(expression)
        return self.evaluated

    async def photograph(self) -> bytes:
        if isinstance(self.photo, Exception):
            raise self.photo
        return self.photo

    async def read(self) -> PageRead:
        return self.page

    async def jev_target(self, node: int) -> PageElement | None:
        return self.jev_targets.get(node)

    def jev_page(self, withhold: WithholdFn) -> FakeDriver:
        self.withhold = withhold
        return self

    async def restore_fields(self, fields: list[FieldValue]) -> int:
        self.restored.extend(fields)
        return len(fields)

    async def disconnect(self) -> None:
        self.disconnected = True


def host_session(session_id: str = "s1") -> BrowserHostSession:
    return BrowserHostSession(
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        fortress=False,
        live_ws=f"ws://host/live/{session_id}",
        start_domain="shop.test",
    )


def record(session_id: str = "s1", user_id: str = "u1") -> NativeBrowserRecord:
    return NativeBrowserRecord(
        user_id=user_id,
        host=host_session(session_id),
        task="Buy the cart",
        source=None,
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
        record=record(),
        driver=cast(PageDriver, driver or FakeDriver()),
        secrets=secrets or RunSecrets({}),
    )
