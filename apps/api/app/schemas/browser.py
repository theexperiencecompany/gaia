"""Schemas for the browser-automation capability.

* ``BrowserCardSnapshot`` union — the ``browser_task_data`` SSE card payloads
  the runner streams (session header, per-step timeline, live-view handoff
  prompt, final result). The frontend folds the accumulated array by ``kind``.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.constants.browser import (
    BrowserEventKind,
    BrowserLoginSource,
    BrowserSessionStatus,
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    LiveViewCloseCode,
    SensitiveCategory,
)
from app.constants.chat import ConversationSource
from app.schemas.common import ResponseModel
from app.utils.sites import site_of
from shared.py.analytics.catalog.properties import Identifier

# ---------------------------------------------------------------------------
# SSE card snapshots (data of a `browser_task_data` tool_data entry)
# ---------------------------------------------------------------------------


class BrowserSessionSnapshot(BaseModel):
    """Immutable snapshot of one browser session's state for the task record."""

    kind: Literal[BrowserEventKind.SESSION] = BrowserEventKind.SESSION
    task: str
    status: BrowserSessionStatus
    session_id: str | None = None
    detail: str | None = None


class BrowserAction(BaseModel):
    """One action the browser agent invoked in a step — its name and arguments.

    The agent's own tool call. Kept structured (not flattened to a string) so the
    chat thread can render it like any other tool call, and so captions can use
    the real target ("Opening github.com") instead of just the verb.
    """

    name: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    # The element's own text, resolved from the DOM ("Add to cart" rather than
    # the bare index), so a caption states what was really touched, not what
    # the model claimed it would touch.
    target: str | None = None


class BrowserStepSnapshot(BaseModel):
    """Immutable snapshot of one agent step for the task record."""

    kind: Literal[BrowserEventKind.STEP] = BrowserEventKind.STEP
    index: int
    goal: str
    actions: list[BrowserAction] = Field(default_factory=list)
    url: str | None = None
    title: str | None = None
    screenshot: str | None = None
    # Wall-clock the agent spent reaching this step (previous step's LLM think +
    # action execution). Surfaced in the card so speed is visible per step.
    elapsed_ms: int | None = None
    #: A hash of the step's frame, equal exactly when two frames are the same image.
    frame_digest: str | None = None


class BrowserHandoffSnapshot(BaseModel):
    """The agent paused at a sensitive step and needs the human to take over."""

    kind: Literal[BrowserEventKind.HANDOFF] = BrowserEventKind.HANDOFF
    handoff_id: str
    category: SensitiveCategory
    #: Set by whoever asks: a step done in the live browser, or a question answered in chat.
    mode: HandoffMode
    reason: str
    session_id: str | None = None
    #: Required, not defaulted: a snapshot that forgot to say it had been
    #: resolved would silently render as still-pending to the user.
    status: HandoffStatus
    #: A sign-in the user finishes here is kept for the next task. False when
    #: login persistence is off, so no surface promises a save that never happens.
    saves_login: bool = False
    #: The one-time link a chat-platform user takes the browser over with; None on a run asked on the web.
    live_view_url: str | None = None
    #: The page a phone app opens to sign in on the phone itself (POST /handoffs/{id}/login takes the
    #: login); None when the step is not a sign-in.
    sign_in_url: str | None = None
    #: The sites, by registrable domain, whose cookies that login may hold: the phone sends no other's.
    sign_in_sites: list[str] = Field(default_factory=list)


class BrowserResultSnapshot(BaseModel):
    """Immutable snapshot of the final result for the task record."""

    kind: Literal[BrowserEventKind.RESULT] = BrowserEventKind.RESULT
    status: BrowserSessionStatus
    success: bool
    summary: str
    steps: int = 0
    # A recap slideshow of every step's screenshot — surfaced on success or failure.
    replay_url: str | None = None


BrowserCardSnapshot = (
    BrowserSessionSnapshot | BrowserStepSnapshot | BrowserHandoffSnapshot | BrowserResultSnapshot
)


class BrowserTaskFrame(BaseModel):
    """One recap frame: a step screenshot plus what the browser was doing."""

    url: str
    caption: str | None = None


class BrowserTaskResponse(BaseModel):
    """One row in the user's browser task history (settings)."""

    id: str
    task: str
    status: BrowserSessionStatus
    success: bool
    steps: int
    created_at: datetime | None
    conversation_id: str
    source: ConversationSource | None
    frames: list[BrowserTaskFrame] = Field(
        description="Recap frames (screenshot + caption), in order."
    )


class LiveCodeRecord(BaseModel):
    """What a short live-view code resolves to: the session it opens, its owner, and the handoff it was sent for."""

    session_id: str
    user_id: str
    handoff_id: str | None = None


class LapsedCodeRecord(BaseModel):
    """What a live-view code was sent for, readable once it opens nothing: whose step, in which conversation."""

    conversation_id: str
    user_id: str
    handoff_id: str


class ShotCodeRecord(BaseModel):
    """What a step-frame code opens: the run whose stored frames it serves."""

    session_id: str


class ReplayRecord(BaseModel):
    """What a replay code opens: the frames the run actually uploaded, each with its caption."""

    session_id: str
    frames: list[BrowserTaskFrame]


class BrowserReplayResponse(BaseModel):
    """Body of ``GET /browser/replays/{code}``: the recap page's frames, in step order."""

    frames: list[BrowserTaskFrame]


class HandoffDecisionRequest(BaseModel):
    """Body of ``POST /browser/handoffs/{handoff_id}/decision``."""

    decision: HandoffDecision
    message: str | None = Field(default=None, max_length=2000)


class HandoffDecisionResponse(BaseModel):
    """Outcome of a handoff decision: accepted with note, cancelled, or errored."""

    handoff_id: str
    status: HandoffStatus


class LinkSignInResponse(BaseModel):
    """What became of a login from a texted link: used, or waiting for its user to say the phone is theirs."""

    #: How the hand-off settled; None while the login waits.
    status: HandoffStatus | None = None
    #: The number the phone shows for its user to send GAIA from their own chat; None once settled.
    confirm_number: str | None = None


class LiveViewTokenResponse(ResponseModel):
    """A short-lived takeover token for opening the cross-origin live view."""

    token: str
    expires_in: int = Field(description="Seconds until the token expires.")
    session_gone_code: LiveViewCloseCode = Field(
        default=LiveViewCloseCode.SESSION_GONE,
        description="The close code the live view ends with once the session is gone: never redial it.",
    )


class BrowserLoginResponse(BaseModel):
    """A saved browser login. Only the domain is exposed — never the encrypted state."""

    domain: str
    updated_at: datetime | None
    expires_at: datetime | None
    # Provenance, present only for logins the CLI imported: source is a
    # BrowserLoginSource value ("import"); the time comes from updated_at.
    source: BrowserLoginSource | None
    source_browser: str | None
    source_ip: str | None


class ImportTokenRecord(BaseModel):
    """What a session-import code resolves to: the user authorised to upload."""

    user_id: str


class ImportTokenResponse(BaseModel):
    """The short-lived code the CLI presents, and how long it lives."""

    token: str
    expires_in_seconds: int


class ImportedCookie(BaseModel):
    """One cookie in a Playwright storage_state. Field aliases match Playwright's
    camelCase exactly, so a dump ``by_alias`` re-emits the shape the browser host
    seeds — this is an external schema boundary, not our own."""

    name: str
    value: str
    domain: str
    path: str = "/"
    expires: float = -1
    http_only: bool = Field(default=False, alias="httpOnly")
    secure: bool = False
    same_site: Literal["Strict", "Lax", "None"] = Field(default="Lax", alias="sameSite")

    model_config = {"populate_by_name": True}


class ImportedLocalStorageItem(BaseModel):
    name: str
    value: str


class ImportedOrigin(BaseModel):
    origin: str
    local_storage: list[ImportedLocalStorageItem] = Field(
        default_factory=list, alias="localStorage"
    )

    model_config = {"populate_by_name": True}


class SignInPageResponse(BaseModel):
    """Where a texted link's sign-in is made on the phone, and the sites whose login may come back."""

    #: The hand-off it settles, which GAIA's app answers as its signed-in user, so a link sent by anyone else takes no login.
    handoff_id: str
    url: str
    sites: list[str]


class SiteLoginRequest(BaseModel):
    """A sign-in the user finished on their own phone: the page it ended on and what that site stored there."""

    url: str
    cookies: list[ImportedCookie]
    origins: list[ImportedOrigin] = Field(default_factory=list)


class BrowserImportRequest(BaseModel):
    """A profile upload from the local CLI: the mint code plus a Playwright
    storage_state (cookies + localStorage), split per host on the server."""

    token: str
    cookies: list[ImportedCookie] = Field(default_factory=list)
    origins: list[ImportedOrigin] = Field(default_factory=list)
    # The browser the CLI read these from ("Arc", "Chrome", …). Recorded as
    # provenance so Settings can show where a saved login was imported from.
    source_browser: Identifier | None = None


class BrowserImportResponse(BaseModel):
    """What landed: the hosts now seeded and how many cookies each carries."""

    imported: list[BrowserLoginResponse] = Field(default_factory=list)
    host_count: int
    cookie_count: int


class BrowserSecret(BaseModel):
    """One credential the user gave for a task, and the one site it may be typed on."""

    value: str = Field(description="The credential exactly as the user gave it.")
    site: str = Field(
        description="The site it belongs to, e.g. github.com: it is typed only there and on "
        "its subdomains."
    )

    @field_validator("site")
    @classmethod
    def _host(cls, site: str) -> str:
        """Keep the site's host alone, without www.; a site naming no host is refused."""
        named = site_of(site)
        if named is None:
            raise ValueError(f"{site!r} names no site")
        return named
