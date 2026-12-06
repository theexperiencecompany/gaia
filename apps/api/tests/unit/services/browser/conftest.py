"""The browser's test seams: the host as the API's client sees it, and a live browser on a scripted page."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from playwright.sync_api import StorageState
import pytest

from app.browser_host.wire import CreatedSession, SessionInfo
from app.constants.browser import BrowserEngine
from app.constants.chat import ConversationSource
from app.services.browser import live as live_mod, session as session_mod
from app.services.browser.driver.page import (
    ActionOutcome,
    BlockingField,
    FieldValue,
    FormField,
    PageDriver,
    PageElement,
    PageForm,
    PageLoad,
    PageRead,
    SignInPage,
)
from app.services.browser.driver.vocabulary import (
    BrowserUseCall,
    extract_call,
    step_call,
)
from app.services.browser.exceptions import BrowserSessionGone
from app.services.browser.live import BrowserOwner, LiveBrowser
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import BrowserHostSession
from app.services.browser.steps import BrowserStep, PageContext
from app.services.browser.store import BrowserRecord


class FakeHostClient:
    """Stands in for host_client: the sessions it opened, the state each holds, and every call made.

    Sessions are numbered s1, s2, ... unless ids are queued; each disposes or is
    read to the state set for it (an empty browser by default). A session in gone
    answers as the host answers a lost one; an error set for a call raises there.
    """

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.engine = BrowserEngine.CHROMIUM
        self.fortress = False
        self.states: dict[str, Any] = {}
        self.gone: set[str] = set()
        self.live = True
        self.create_errors: dict[str, Exception] = {}
        self.delete_errors: dict[str, Exception] = {}
        self.renew_errors: list[Exception] = []
        self.created: list[tuple[StorageState | None, str]] = []
        self.deleted: list[tuple[str, str]] = []
        self.reads: list[tuple[str, str]] = []
        #: Each lease asked of the host: the session, its host and how many seconds it holds.
        self.renewals: list[tuple[str, str, float]] = []
        self.probes: list[tuple[str, str, float]] = []

    def _alive(self, session_id: str, host_url: str) -> None:
        if session_id in self.gone:
            raise BrowserSessionGone(
                f"Browser host returned 404 for {host_url}/sessions/{session_id}"
            )

    async def create_session(
        self, storage_state: StorageState | None, host_url: str
    ) -> CreatedSession:
        session_id = self.ids.pop(0) if self.ids else f"s{len(self.created) + 1}"
        if session_id in self.create_errors:
            raise self.create_errors[session_id]
        self.created.append((storage_state, host_url))
        return CreatedSession(
            session_id=session_id,
            cdp_ws=f"ws://host/cdp/{session_id}",
            live_ws=f"ws://host/live/{session_id}",
            engine=self.engine,
            fortress=self.fortress,
        )

    async def delete_session(self, session_id: str, host_url: str) -> StorageState:
        self.deleted.append((session_id, host_url))
        if session_id in self.delete_errors:
            raise self.delete_errors[session_id]
        self._alive(session_id, host_url)
        return self._state(session_id)

    async def read_storage_state(self, session_id: str, host_url: str) -> StorageState:
        self.reads.append((session_id, host_url))
        self._alive(session_id, host_url)
        return self._state(session_id)

    async def renew_session_lease(self, session_id: str, host_url: str, seconds: float) -> None:
        self.renewals.append((session_id, host_url, seconds))
        if self.renew_errors:
            raise self.renew_errors.pop(0)
        self._alive(session_id, host_url)

    async def get_session(self, session_id: str, host_url: str, *, timeout: float) -> SessionInfo:
        self.probes.append((session_id, host_url, timeout))
        self._alive(session_id, host_url)
        return SessionInfo(session_id=session_id, live=self.live)

    def _state(self, session_id: str) -> StorageState:
        state: StorageState = self.states.get(session_id, {"cookies": [], "origins": []})
        return state


@pytest.fixture
def host_client(monkeypatch: pytest.MonkeyPatch) -> FakeHostClient:
    """Put a FakeHostClient where the session lifecycle reaches the browser host."""
    fake = FakeHostClient()
    monkeypatch.setattr(session_mod, "host_client", fake)
    return fake


@pytest.fixture(autouse=True)
def leases(monkeypatch: pytest.MonkeyPatch) -> FakeHostClient:
    """Answer the lease every record write holds its host context for: no test here reaches a real host."""
    fake = FakeHostClient()
    monkeypatch.setattr(live_mod, "host_client", fake)
    return fake


_next_id = iter(range(1, 100_000))


def form(*, substantial: bool, button: PageElement | None = None) -> PageForm:
    """Return a form of one search box, or of four plain fields (substantial), whose Enter presses button."""
    count = 4 if substantial else 1
    fields = tuple(FormField(type="text", autocomplete="") for _ in range(count))
    return PageForm(fields=fields, frames=0, default_button=button, toggle_texts=())


def element(
    label: str = "Name",
    *,
    tag: str = "input",
    input_type: str = "text",
    form: PageForm | None = None,
) -> PageElement:
    """Return an element with no role, toggle texts or link method; vary those with model_copy."""
    return PageElement(
        tag=tag,
        input_type=input_type,
        role="",
        label=label,
        toggle_texts=(),
        editable=False,
        method="",
        document_url="https://shop.test/cart",
        frame_src="",
        ancestry=(),
        error_code="",
        autocomplete="",
        inputmode="",
        max_length=0,
        form=form,
    )


def button(label: str, *, substantial: bool = False) -> PageElement:
    """Return a submit button labelled label in a form, substantial or not."""
    return element(label, tag="button", input_type="submit", form=form(substantial=substantial))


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
        self.elements_by_index = dict(elements or {})
        self.current_url = url
        self.focused = "AB12"
        #: Stands in for the CdpTab Jev drives; fill hands it to JevPage untouched.
        self.tab: object = object()
        self.page = page or PAGE
        self.outcomes: dict[str, ActionOutcome] = {}
        #: Outcomes an action answers with in turn, before falling back to outcomes.
        self.queued: dict[str, list[ActionOutcome]] = {}
        self.moves: dict[str, str] = {}
        self.switches: dict[str, str] = {}
        #: The element that has focus, which an Enter press reaches; None when nothing has.
        self.focused_on: PageElement | None = None
        #: How many times the page was read (and numbered afresh).
        self.reads = 0
        self.photo: bytes | Exception = b"jpeg"
        self.acted: list[tuple[str, dict[str, object], object]] = []
        self.readers: list[object] = []
        self.disconnected = False
        #: The field values put back on the page, as restore_fields was given them.
        self.restored: list[FieldValue] = []
        #: Elements Jev's own snapshot numbered, by node.
        self.jev_targets: dict[int, PageElement] = {}
        self.stalls: object = object()
        #: What the page's fields hold, as page_state digests it.
        self.form_state = ""
        #: The page's sign-in state now: no password field unless a test sets one.
        self.signing_in = SignInPage(
            password_field=False, password_empty=False, password_invalid=False, alert=""
        )
        #: The fields the page's own validation holds a submit on, as blocking_fields reads them.
        self.blocking: list[BlockingField] = []
        #: The numbered field each numbered <label> stands for.
        self.label_fields: dict[int, int] = {}
        #: How the page's last load went; None reads as the current URL loaded with a 200.
        self.loaded: PageLoad | None = None
        #: What the page says of itself, as page_context reads it.
        self.context = PageContext(title="Cart")

    async def load(self) -> PageLoad:
        return self.loaded or PageLoad(url=self.current_url, error_code="", status=200)

    async def blocking_fields(self) -> list[BlockingField]:
        return list(self.blocking)

    async def page_state(self) -> str:
        return f"{self.current_url}#{self.form_state}"

    async def sign_in_page(self) -> SignInPage:
        return self.signing_in

    async def element(self, index: int) -> PageElement | None:
        return self.elements_by_index.get(index)

    async def labelled_field(self, index: int) -> int:
        return self.label_fields.get(index, index)

    async def run_step(self, step: BrowserStep, sensitive_data: object) -> ActionOutcome:
        return self._act(step_call(step), sensitive_data, None)

    async def extract(self, query: str, reader: object) -> ActionOutcome:
        return self._act(extract_call(query), None, reader)

    def _act(self, call: BrowserUseCall, sensitive_data: object, reader: object) -> ActionOutcome:
        """Record the Browser-Use action the real driver would run, and answer as the test set it to."""
        name = call.name
        self.acted.append((name, dict(call.params), sensitive_data))
        self.readers.append(reader)
        if name in self.moves:
            self.current_url = self.moves[name]
        self.focused = self.switches.get(name, self.focused)
        if queued := self.queued.get(name):
            return queued.pop(0)
        return self.outcomes.get(name, ActionOutcome(error=None, content=None))

    async def url(self) -> str:
        return self.current_url

    def focused_tab(self) -> str | None:
        return self.focused

    async def page_context(self) -> PageContext:
        return self.context

    async def focused_element(self) -> PageElement | None:
        return self.focused_on

    async def elements(self) -> dict[int, PageElement]:
        return dict(self.elements_by_index)

    async def photograph(self) -> bytes:
        if isinstance(self.photo, Exception):
            raise self.photo
        return self.photo

    async def read(self) -> PageRead:
        self.reads += 1
        return self.page

    async def jev_target(self, node: int) -> PageElement | None:
        return self.jev_targets.get(node)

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


def record(session_id: str = "s1", user_id: str = "u1") -> BrowserRecord:
    return BrowserRecord(
        user_id=user_id,
        host=host_session(session_id),
        task="Buy the cart",
        source=None,
        opened_at=0.0,
    )


def browser_owner(
    user_id: str = "u1",
    conversation_id: str = "c1",
    *,
    root_request_id: str | None = None,
    source: ConversationSource | None = None,
    stream_id: str | None = None,
    said_by_user: tuple[str, ...] = (),
) -> BrowserOwner:
    """Return the owner of a call with no request, surface or run unless the test names one."""
    return BrowserOwner(
        user_id=user_id,
        conversation_id=conversation_id,
        root_request_id=root_request_id,
        source=source,
        stream_id=stream_id,
        said_by_user=said_by_user,
    )


def live_browser(
    driver: FakeDriver | None = None,
    *,
    owner: BrowserOwner | None = None,
    secrets: RunSecrets | None = None,
) -> LiveBrowser:
    owner = owner or browser_owner()
    return LiveBrowser(
        owner=owner,
        record=record(user_id=owner.user_id),
        driver=cast(PageDriver, driver or FakeDriver()),
        secrets=secrets or RunSecrets({}),
    )
