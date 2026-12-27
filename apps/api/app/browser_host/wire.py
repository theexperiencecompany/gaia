"""The browser host's REST bodies, declared once for the host that sends them and the API that reads them."""

from __future__ import annotations

from enum import StrEnum

from playwright.sync_api import StorageState
from pydantic import BaseModel, ConfigDict, Field

from app.browser_host.sandbox_wire import RefusalKind
from app.constants.browser import (
    BROWSER_SESSION_LEASE_MAX_SECONDS,
    BrowserEngine,
    IrreversibleKind,
    UserOnlyStep,
)


class CreateSessionRequest(BaseModel):
    """Create-session payload: storage state to seed the new context, and the user, who keeps one address."""

    storage_state: StorageState | None = None
    user_id: str | None = None


class LeaseRequest(BaseModel):
    """Renew-lease payload: how long the context lives from now, the lifetime of the record it backs."""

    seconds: float = Field(gt=0, le=BROWSER_SESSION_LEASE_MAX_SECONDS)


class BrowserHolder(StrEnum):
    """Who drives the browser now: GAIA, or the user it handed a step to."""

    AGENT = "agent"
    USER = "user"


class HolderRequest(BaseModel):
    """Who the browser is given to."""

    holder: BrowserHolder


class SeedLoginRequest(BaseModel):
    """A login to add to an open session, and the page to open signed in."""

    url: str
    storage_state: StorageState


class CellRunningRequest(BaseModel):
    """How long the agent's code may run from now, 0 once it has ended: the page stays awake meanwhile."""

    seconds: float = Field(ge=0, le=BROWSER_SESSION_LEASE_MAX_SECONDS)


class CreatedSession(BaseModel):
    """A session the host created: its CDP and live-view websocket URLs and the engine it runs on."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    cdp_ws: str
    live_ws: str
    engine: BrowserEngine


class StorageStateResponse(BaseModel):
    """A context's cookies and localStorage, read live or as it was disposed."""

    storage_state: StorageState


class SessionInfo(BaseModel):
    """Live status for a session: whether it serves, and its focused page's url and title."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    live: bool
    url: str | None = None
    title: str | None = None


class HealthResponse(BaseModel):
    """Host health probe: engine liveness plus a real CDP round-trip result."""

    ok: bool
    sessions: int
    engine_up: bool
    cdp_responsive: bool


class RefusalInfo(BaseModel):
    """A command the CDP gate stopped, as the host recorded it (gate_records.Refusal)."""

    model_config = ConfigDict(frozen=True)

    refusal_id: str
    kind: RefusalKind
    #: What it would have done, in the user's words.
    summary: str
    url: str
    #: What a needs_approval step commits; None when its words name no final step.
    final: IrreversibleKind | None
    #: Which step only the user takes, for a user_only refusal.
    user_only: UserOnlyStep | None
    #: The page JavaScript a needs_check refusal stopped, "" otherwise.
    code: str
    #: Whether a permit can let it through (never for a user-only step).
    permittable: bool


class RefusalVerdict(BaseModel):
    """The page check's verdict on held page JavaScript: the final step it takes, in the user's words."""

    final: IrreversibleKind
    summary: str = Field(min_length=1)


class TypeSecretRequest(BaseModel):
    """GAIA's own typing of a secret into the focused field, only on the secret's site."""

    text: str = Field(min_length=1)
    site: str = Field(min_length=1)


class TypedSecret(BaseModel):
    """Where the secret was typed: the field's page host."""

    host: str


class ConflictReason(StrEnum):
    """Why the host can never take a step as asked: a 409's detail."""

    NOT_PERMITTABLE = "not_permittable"
    REFUSAL_NOT_FOUND = "refusal_not_found"
    #: A verdict for a refusal that was not held for a check.
    NOT_JUDGEABLE = "not_judgeable"
    #: A login whose page is not at a public address.
    ADDRESS_NOT_PUBLIC = "address_not_public"
    #: A login whose page did not open, or would not store it.
    LOGIN_NOT_TAKEN = "login_not_taken"
    FIELD_NOT_ON_SITE = "field_not_on_site"
    FIELD_NOT_FOR_SECRET = "field_not_for_secret"  # nosec B105 -- a refusal reason, not a credential


class HostConflict(BaseModel):
    """A 409's body."""

    detail: ConflictReason


class PageLoad(BaseModel):
    """How the focused page's last load went."""

    model_config = ConfigDict(frozen=True)

    #: The document's URL: chrome-error:// when the browser shows its own error page.
    url: str
    #: The code the browser's error page shows (ERR_CONNECTION_REFUSED), "" elsewhere.
    error_code: str
    #: The main document's HTTP status, 0 when the page did not say.
    status: int


class FieldValue(BaseModel):
    """What a visible form control holds, by the label a person reads; a password shows only that it is set."""

    model_config = ConfigDict(frozen=True)

    label: str
    value: str


class FieldValues(BaseModel):
    """The focused page's filled-in controls, read to keep them across a pause or put them back after it."""

    fields: list[FieldValue]


class RestoredFields(BaseModel):
    """How many recorded values landed back on the page."""

    restored: int
