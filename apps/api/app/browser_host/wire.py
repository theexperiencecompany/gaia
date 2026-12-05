"""The browser host's REST bodies, declared once for the host that sends them and the API that reads them."""

from __future__ import annotations

from playwright.sync_api import StorageState
from pydantic import BaseModel, ConfigDict, Field

from app.constants.browser import BROWSER_SESSION_LEASE_MAX_SECONDS, BrowserEngine


class CreateSessionRequest(BaseModel):
    """Create-session payload: optional storage state to seed the new context."""

    storage_state: StorageState | None = None


class LeaseRequest(BaseModel):
    """Renew-lease payload: how long the context lives from now, the lifetime of the record it backs."""

    seconds: float = Field(gt=0, le=BROWSER_SESSION_LEASE_MAX_SECONDS)


class CreatedSession(BaseModel):
    """A session the host created: its CDP and live-view websocket URLs and the engine it runs on."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    cdp_ws: str
    live_ws: str
    engine: BrowserEngine
    #: The engine is Fortress, which fingerprints itself, so the API adds no stealth script.
    #: Defaults False because a host older than Fortress omits the key and never runs it.
    fortress: bool = False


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
