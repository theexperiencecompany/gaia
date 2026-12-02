"""Schemas for the browser-automation capability.

* ``BrowserCardSnapshot`` union — the ``browser_task_data`` SSE card payloads
  the runner streams (session header, per-step timeline, live-view handoff
  prompt, final result). The frontend folds the accumulated array by ``kind``.
* ``HandoffRequest`` — internal runner→tool contract for a mid-run handoff.
"""

from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants.browser import (
    BrowserEventKind,
    BrowserSessionStatus,
    EngineFailure,
    HandoffDecision,
    HandoffMode,
    HandoffStatus,
    SensitiveCategory,
)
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


class BrowserActionOutput(BaseModel):
    """The result text of one executed browser action, by its position in the step.

    A step's action rows show what the agent *called*; this carries what each
    call *returned* (extracted text, or an error) so the tool thread can show the
    outcome, not just the attempt. Positional because it is matched back to the
    action row the mirror already emitted for the same step and position.
    """

    position: int
    output: str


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


class BrowserResultSnapshot(BaseModel):
    """Immutable snapshot of the final result for the task record."""

    kind: Literal[BrowserEventKind.RESULT] = BrowserEventKind.RESULT
    status: BrowserSessionStatus
    success: bool
    summary: str
    steps: int = 0
    # A recap slideshow of every step's screenshot — surfaced on success or failure.
    replay_url: str | None = None
    # What the user said while the run went: messages, and notes left with a
    # handoff. The closing reply is written against the original request otherwise.
    user_notes: list[str] = Field(default_factory=list)
    # The notes among them that replaced the request, as comms' browser_step_done marked them.
    redirects: list[str] = Field(default_factory=list)


BrowserCardSnapshot = (
    BrowserSessionSnapshot | BrowserStepSnapshot | BrowserHandoffSnapshot | BrowserResultSnapshot
)


class HandoffRecord(BaseModel):
    """The Redis-side state of one live-view handoff (see ``services/browser/handoff.py``)."""

    status: HandoffStatus
    user_id: str
    conversation_id: str
    #: The browser job paused on it: a stop said in reply stops this job, never another at the address.
    job_id: str
    reason: str = ""
    # Optional free-text note the user sends back when continuing ("just grab the
    # photo, skip the login"). Delivered to the agent as guidance on resume.
    message: str | None = None
    #: Where a chat reply resolves it (handoff.reply_address).
    reply_address: str = ""


class NewHandoff(BaseModel):
    """A handoff a run is about to pause on: its job and owner, why, and where a chat reply answers it."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    user_id: str
    conversation_id: str
    reason: str = ""
    #: The reply address (handoff.reply_address).
    reply_to: str = ""


class HandoffOutcome(BaseModel):
    """How a handoff resolved: the terminal status plus the user's optional note."""

    status: HandoffStatus
    message: str | None = None
    #: The note replaces the task: only comms' browser_step_done says so, never a plain note.
    redirect: bool = False
    #: Why a FAILED handoff failed.
    cause: EngineFailure | None = None


class LiveCodeRecord(BaseModel):
    """What a short live-view code resolves to: the session it opens, its owner, and the handoff it was sent for."""

    session_id: str
    user_id: str
    handoff_id: str | None = None


class ShotCodeRecord(BaseModel):
    """What a step-frame code opens: the run whose stored frames it serves."""

    session_id: str


class ReplayRecord(BaseModel):
    """What a replay code opens: the screenshots the run actually uploaded."""

    session_id: str
    shots: list[str]


# ---------------------------------------------------------------------------
# Internal runner→tool contract
# ---------------------------------------------------------------------------


class HandoffRequest(BaseModel):
    """What the agent asks the user for: a step to finish on the page, or a value to reply with."""

    category: SensitiveCategory
    mode: HandoffMode
    reason: str

    @model_validator(mode="after")
    def _a_question_is_not_sensitive(self) -> Self:
        """Refuse a payment, sign-in or irreversible step asked as a question: those happen on the page."""
        if self.mode is HandoffMode.REPLY and self.category is not SensitiveCategory.NONE:
            raise ValueError(f"a {self.category.value} step is taken over, never asked as a reply")
        return self


class HandoffDecisionRequest(BaseModel):
    """Body of ``POST /browser/handoffs/{handoff_id}/decision``."""

    decision: HandoffDecision
    message: str | None = Field(default=None, max_length=2000)


class HandoffDecisionResponse(BaseModel):
    """Outcome of a handoff decision: accepted with note, cancelled, or errored."""

    handoff_id: str
    status: HandoffStatus


class LiveViewTokenResponse(BaseModel):
    """A short-lived takeover token for opening the cross-origin live view."""

    token: str
    expires_in: int = Field(description="Seconds until the token expires.")


class BrowserTaskFrame(BaseModel):
    """One recap frame: a step screenshot plus what the agent was doing."""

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
    source: str
    frames: list[BrowserTaskFrame] = Field(
        description="Recap frames (screenshot + caption), in order."
    )


class BrowserLoginResponse(BaseModel):
    """A saved browser login. Only the domain is exposed — never the encrypted state."""

    domain: str
    updated_at: datetime | None
    expires_at: datetime | None
    # Provenance, present only for logins the CLI imported: source is a
    # BrowserLoginSource value ("import"); the time comes from updated_at.
    source: str | None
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


class BrowserTaskSecret(BaseModel):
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
