"""The browser's test seams: the browser host as the API's client sees it, and a live browser on it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from playwright.sync_api import StorageState
import pytest

from app.browser_host.sandbox_wire import RefusalKind
from app.browser_host.wire import (
    ConflictReason,
    CreatedSession,
    FieldValue,
    HeldRefusals,
    PageLoad,
    RefusalInfo,
    SessionInfo,
)
from app.constants.browser import BrowserEngine, IrreversibleKind
from app.constants.chat import ConversationSource
from app.services.browser import (
    cards,
    held_steps,
    live as live_mod,
    python_cell,
    session as session_mod,
)
from app.services.browser.exceptions import BrowserHostConflict, BrowserSessionGone
from app.services.browser.host_client import HostAddress
from app.services.browser.live import BrowserOwner, LiveBrowser
from app.services.browser.secrets import RunSecrets
from app.services.browser.session import BrowserHostSession
from app.services.browser.store import BrowserRecord
from tests._harness.waits import never

if TYPE_CHECKING:
    from app.browser_host.wire import BrowserHolder


class FakeHostClient:
    """Stands in for host_client: the sessions it opened, the state each holds, and every call made.

    Sessions are numbered s1, s2, ... unless ids are queued; each disposes or is
    read to the state set for it (an empty browser by default). A session in gone
    answers as the host answers a lost one; an error set for a call raises there.
    """

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.engine = BrowserEngine.CHROMIUM
        #: The focused page the host reports for every session.
        self.url: str | None = "https://shop.test/cart"
        self.title: str | None = "Cart"
        #: What the focused page's fields hold, as read_fields reads them.
        self.fields: list[FieldValue] = []
        self.restored: list[FieldValue] = []
        self.photo: bytes | Exception = b"jpeg"
        #: How each focused page's load went, read in turn; a loaded page once they run out.
        self.loads: list[PageLoad] = []
        #: The gate's refusals by id; a permit of one not permittable is a conflict.
        self.refusals: dict[str, RefusalInfo] = {}
        self.permitted: list[str] = []
        #: The requests the host holds, handed out one look at a time; None on an engine that holds none.
        self.held_sends: list[list[str]] | None = None
        self.sends_ended = 0
        #: Secrets the host typed, with the site each was bound to; a typing_refused reason refuses.
        self.typed: list[tuple[str, str]] = []
        self.typing_refused: ConflictReason | None = None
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
        #: Who each session was given to, in turn.
        self.holders: list[tuple[str, BrowserHolder]] = []

    async def next_sends(self, host: HostAddress, after: int) -> HeldRefusals:
        self._alive(host)
        if self.held_sends is None:
            return HeldRefusals(holds=False, refusal_ids=[], place=0)
        if not self.held_sends:
            await never()
        return HeldRefusals(holds=True, refusal_ids=self.held_sends.pop(0), place=after + 1)

    async def end_sends(self, host: HostAddress) -> None:
        self._alive(host)
        self.sends_ended += 1

    def _alive(self, host: HostAddress) -> None:
        session_id, host_url = host.session_id, host.host_url
        if not (
            isinstance(session_id, str) and session_id and isinstance(host_url, str) and host_url
        ):
            raise TypeError(f"the host is asked for session {session_id!r} at {host_url!r}")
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
        )

    async def delete_session(self, host: HostAddress) -> StorageState:
        session_id, host_url = host.session_id, host.host_url
        self.deleted.append((session_id, host_url))
        if session_id in self.delete_errors:
            raise self.delete_errors[session_id]
        self._alive(host)
        return self._state(session_id)

    async def read_storage_state(self, host: HostAddress) -> StorageState:
        session_id, host_url = host.session_id, host.host_url
        self.reads.append((session_id, host_url))
        self._alive(host)
        return self._state(session_id)

    async def renew_session_lease(self, host: HostAddress, seconds: float) -> None:
        session_id, host_url = host.session_id, host.host_url
        self.renewals.append((session_id, host_url, seconds))
        if self.renew_errors:
            raise self.renew_errors.pop(0)
        self._alive(host)

    async def get_session(self, host: HostAddress, *, timeout: float = 10.0) -> SessionInfo:
        session_id, host_url = host.session_id, host.host_url
        self.probes.append((session_id, host_url, timeout))
        self._alive(host)
        return SessionInfo(session_id=session_id, live=self.live, url=self.url, title=self.title)

    async def read_load(self, host: HostAddress) -> PageLoad:
        self._alive(host)
        if self.loads:
            return self.loads.pop(0)
        return PageLoad(url=self.url or "", error_code="", status=200)

    async def give_browser(self, host: HostAddress, holder: BrowserHolder) -> None:
        self._alive(host)
        self.holders.append((host.session_id, holder))

    async def read_fields(self, host: HostAddress) -> list[FieldValue]:
        self._alive(host)
        return list(self.fields)

    async def restore_fields(self, host: HostAddress, fields: list[FieldValue]) -> int:
        self._alive(host)
        self.restored.extend(fields)
        return len(fields)

    async def screenshot(self, host: HostAddress) -> bytes:
        self._alive(host)
        if isinstance(self.photo, Exception):
            raise self.photo
        return self.photo

    async def read_refusal(self, host: HostAddress, refusal_id: str) -> RefusalInfo:
        self._alive(host)
        if refusal_id not in self.refusals:
            raise BrowserHostConflict(ConflictReason.REFUSAL_NOT_FOUND)
        return self.refusals[refusal_id]

    async def permit_refusal(self, host: HostAddress, refusal_id: str) -> None:
        refusal = await self.read_refusal(host, refusal_id)
        if not refusal.permittable:
            raise BrowserHostConflict(ConflictReason.NOT_PERMITTABLE)
        self.permitted.append(refusal_id)

    async def judge_refusal(
        self, host: HostAddress, refusal_id: str, final: IrreversibleKind, summary: str
    ) -> None:
        """Turn held JavaScript into a step awaiting approval, as the host's gate record does."""
        refusal = await self.read_refusal(host, refusal_id)
        if refusal.kind is not RefusalKind.NEEDS_CHECK:
            raise BrowserHostConflict(ConflictReason.NOT_JUDGEABLE)
        self.refusals[refusal_id] = refusal.model_copy(
            update={"kind": RefusalKind.NEEDS_APPROVAL, "final": final, "summary": summary}
        )

    async def type_secret(self, host: HostAddress, text: str, site: str) -> str:
        self._alive(host)
        if self.typing_refused is not None:
            raise BrowserHostConflict(self.typing_refused)
        self.typed.append((text, site))
        return site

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
    """Answer every call the live browser makes of its host: no test here reaches a real host."""
    fake = FakeHostClient()
    for module in (live_mod, cards, python_cell, held_steps):
        monkeypatch.setattr(module, "host_client", fake)
    return fake


def host_session(session_id: str = "s1") -> BrowserHostSession:
    return BrowserHostSession(
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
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
    *,
    owner: BrowserOwner | None = None,
    secrets: RunSecrets | None = None,
) -> LiveBrowser:
    owner = owner or browser_owner()
    return LiveBrowser(
        owner=owner,
        record=record(user_id=owner.user_id),
        secrets=secrets or RunSecrets({}),
    )
