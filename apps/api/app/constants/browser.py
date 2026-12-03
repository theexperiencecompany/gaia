"""Constants for the browser-automation capability.

Single source of truth for the SSE card-event keys, the Redis key namespaces,
the browser's bounds and the copy the executor and the user read.
Values a deployment may tune live in settings; values that are part of the
wire/UI contract live here so backend and frontend cannot drift.

A final step (a submit, payment, consent, send or delete) goes to the user through
the shared HIL system: browser_submit is the browser category's one destructive
tool. A sign-in, code, payment or CAPTCHA the user does themselves goes through
browser_handoff.
"""

from enum import Enum, StrEnum
from typing import Literal

# ---------------------------------------------------------------------------
# Tool identity
# ---------------------------------------------------------------------------
BROWSER_TOOL_CATEGORY = "browser"
#: Browser-Use's file-writing actions: no task needs them, and each costs a step shown to the
#: user. read_file stays: a long extract is saved to a file the agent reads back with it.
BROWSER_EXCLUDED_ACTIONS = ("write_file", "replace_file", "save_as_pdf")


class BrowserEngine(StrEnum):
    """Which browser binary gaia-browser-host launches behind its CDP plane.

    CHROMIUM is the default headless-shell path. OBSCURA runs the Obscura CDP
    server beside it, a drop-in over the same CDP, selected by BROWSER_ENGINE."""

    CHROMIUM = "chromium"
    OBSCURA = "obscura"


class EngineFailure(StrEnum):
    """How the browser engine under a run failed it, as its host reports it.

    Either one sends the run to the fallback engine; a run that failed on an
    engine still serving its session did not fail because of the engine.
    """

    #: The engine process died or the host lost the session: 404, or not live.
    SESSION_GONE = "session_gone"
    #: The host did not answer for the session: the engine is wedged or the host is down.
    UNRESPONSIVE = "unresponsive"


# ---------------------------------------------------------------------------
# SSE card-event key (must match tool_fields in chat_models.py and the frontend TOOL_RENDERERS/toolRegistry registration).
# ---------------------------------------------------------------------------
BROWSER_TASK_EVENT = "browser_task_data"


class BrowserEventKind(str, Enum):
    """Discriminator for a single browser_task_data snapshot entry."""

    SESSION = "session"
    STEP = "step"
    HANDOFF = "handoff"
    RESULT = "result"


class BrowserSessionStatus(str, Enum):
    """Lifecycle state of a browser session: working, then how it ended."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SensitiveCategory(str, Enum):
    """Why a planned browser step is sensitive."""

    NONE = "none"
    PAYMENT = "payment"
    CREDENTIALS = "credentials"
    IRREVERSIBLE = "irreversible"


class HandoffMode(StrEnum):
    """How the user settles a handoff: on the page in the live browser, or by replying in chat."""

    TAKE_OVER = "take_over"
    REPLY = "reply"


class HandoffStatus(str, Enum):
    """State of a live-view handoff: pending, completed, cancelled, expired, or failed."""

    PENDING = "pending"
    COMPLETED = "completed"  # user finished the step in live-view → resume
    CANCELLED = "cancelled"  # user cancelled, or the run was stopped → abort
    TIMEOUT = "timeout"  # nobody acted → abort
    FAILED = "failed"  # the browser the user was sent to is gone → abort


class HandoffDecision(str, Enum):
    """User decision on a pending handoff, or a note-only reply."""

    CONTINUE = "continue"
    CANCEL = "cancel"


#: The status a handoff settles with on each decision.
HANDOFF_DECISION_STATUS: dict[HandoffDecision, HandoffStatus] = {
    HandoffDecision.CONTINUE: HandoffStatus.COMPLETED,
    HandoffDecision.CANCEL: HandoffStatus.CANCELLED,
}


class BrowserLoginSource(StrEnum):
    """Where a saved login came from.

    Absent for logins acquired by browsing; stamped on the per-host docs the
    gaia connect CLI import writes."""

    IMPORT = "import"


class BrowserUseAction(StrEnum):
    """The Browser-Use actions GAIA reads by name: to caption them, to guard what they type or read."""

    NAVIGATE = "navigate"
    SEARCH = "search"
    SEARCH_PAGE = "search_page"
    CLICK = "click"
    INPUT = "input"
    SEND_KEYS = "send_keys"
    SELECT_DROPDOWN = "select_dropdown"
    SCROLL = "scroll"
    SCROLL_TO_TEXT = "scroll_to_text"
    GO_BACK = "go_back"
    WAIT = "wait"
    UPLOAD_FILE = "upload_file"
    SWITCH = "switch"
    CLOSE = "close"
    EXTRACT = "extract"
    FIND_ELEMENTS = "find_elements"
    DONE = "done"


# --- Redis handoff bridge ---
# Browser-session continue/cancel signal only, not tool-call approval
# (the shared HIL system owns that).
BROWSER_HANDOFF_KEY_PREFIX = "browser:handoff:"
# How long a handoff's keys outlive its window, so a late tap reads as late, not unknown.
BROWSER_HANDOFF_RETENTION_SECONDS = 3600
# Only bounds a leaked session registry entry; a released browser unregisters itself.
BROWSER_SESSION_REGISTRY_TTL_SECONDS = 2 * 3600
# Maps where the user's chat reply arrives (handoff.reply_address) to the one
# in-flight handoff, so a plain reply ("yeah I paid, continue") can resolve it,
# the text-channel equivalent of the card's buttons. Both converge on resolve_handoff.
BROWSER_HANDOFF_REPLY_KEY_PREFIX = "browser:handoff:reply:"
# A host session lives on a lease its live browser renews while its record lives, paused
# or not; one it stops renewing (its process died) is disposed when the lease runs out.
BROWSER_SESSION_LEASE_SECONDS = 90.0
# Three renewals per lease, so one slow or lost renewal never costs a live run its browser.
BROWSER_SESSION_LEASE_RENEW_SECONDS = BROWSER_SESSION_LEASE_SECONDS / 3


#: Where the browser routers sit under API_V1_PREFIX. The routers spell it as a literal, the
#: only form tools/evlog_map resolves; links build on this one.
BROWSER_ROUTE_PREFIX = "/browser"

# A short capability code for the bot's live-view link ({FRONTEND_URL}/live/{code}):
# the code IS the secret and maps to the session + owner in Redis, so the link
# carries no 32-char session id and no long ?t= token. One per handoff, revoked on settle.
BROWSER_LIVE_CODE_KEY_PREFIX = "browser:livecode:"
BROWSER_LIVE_CODE_HANDOFF_PREFIX = "browser:livecode:handoff:"
# Pub/sub channel a revoked code is announced on, so a socket it opened closes at once.
BROWSER_LIVE_CODE_REVOKED_PREFIX = "browser:livecode:revoked:"

# Replay: a short code maps to a finished session's screenshot set, so the recap
# link ({HOST}/api/v1/browser/replays/{code}) plays every step back as a slideshow.
# Longer-lived than the live code — a recap should still open days later.
BROWSER_REPLAY_CODE_KEY_PREFIX = "browser:replay:"
BROWSER_REPLAY_CODE_TTL_SECONDS = 7 * 24 * 3600
# Bytes of entropy for the code (token_urlsafe → ~1.3 chars/byte, so ~12 chars).
BROWSER_LIVE_CODE_ENTROPY_BYTES = 9

# Step frames kept in Redis when no object store is configured, served back
# through a code of their own so the frames are not enumerable by session id.
# One code per run: code -> run, and run -> code so every step reuses it.
BROWSER_SHOT_CODE_KEY_PREFIX = "browser:shotcode:"
BROWSER_SHOT_SESSION_KEY_PREFIX = "browser:shotsess:"
BROWSER_SHOT_FRAME_KEY_PREFIX = "browser:shot:"

# Session-import handoff: a short-lived, single-use code minted for a signed-in
# web user that the local gaia connect CLI presents to upload the extracted
# browser profile. Short TTL: redeemed within seconds; single-use: authorises writing the user's whole login state.
BROWSER_IMPORT_TOKEN_KEY_PREFIX = "browser:import:"  # nosec B105 -- Redis key prefix, not a credential
BROWSER_IMPORT_TOKEN_TTL_SECONDS = 600
BROWSER_IMPORT_TOKEN_ENTROPY_BYTES = 32

# Saved-site session data (browser_profiles) auto-expires this long after last use.
# A Mongo TTL index on ``updated_at`` reclaims it; every use refreshes the clock.
BROWSER_PROFILE_TTL_DAYS = 90
BROWSER_PROFILE_TTL_SECONDS = BROWSER_PROFILE_TTL_DAYS * 24 * 3600

# Why a button's decision on a handoff was refused: the web card's, or the bot live-view page's.
BROWSER_HANDOFF_NOT_OWNED_DETAIL = "Not authorized to resolve this handoff"
BROWSER_HANDOFF_GONE_DETAIL = "Handoff not found or expired"
BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL = "This live view is no longer waiting"


#: The reasoning efforts the browser's own model can be sent.
BrowserModelEffort = Literal["none", "minimal", "low", "medium", "high"]
# A top-level load silent this long is stopped, as a person presses Stop. herokuapp's 778
# answers (2026-10-02) took up to 30.98 s (its router 503s at 30.6 s); 15 s cut off a login
# answering at 28.7 s, so 35 s stops only a server gone silent (stalled_loads).
BROWSER_LOAD_STALL_SECONDS = 35.0
BROWSER_LOAD_STOP_TIMEOUT_SECONDS = 5.0
#: What the agent reads about a load the browser stopped: the plain fact, no retry rule.
BROWSER_LOAD_STALLED_NOTE = (
    "{url} did not respond within {seconds:.0f} s, so its loading was stopped and the tab "
    "stayed on the page it was on."
)
#: The same, when the page the tab stayed on had stalled loading too and the stop cut it short.
BROWSER_LOAD_STALLED_CUT_SHORT_NOTE = (
    "{url} did not respond within {seconds:.0f} s, so its loading was stopped. The page the "
    "tab stayed on, {page}, had not finished loading either and was stopped with it, so its "
    "scripts may not have run: open it again before using it."
)
# The longest one browser model call may take.
BROWSER_MODEL_LLM_TIMEOUT_SECONDS = 180


# Desktop viewport (the ~800x600 CDP default collapses sites to mobile layout). The live
# view caps its stream at this same size (screencast.py imports it): wider only buys a
# downscaled stream, a takeover coordinate mismatch and bigger vision payloads.
BROWSER_VIEWPORT_WIDTH = 1280
BROWSER_VIEWPORT_HEIGHT = 800


# --- Jev decision policy ---
class JevOperation(StrEnum):
    """One Jev choice per step; CLICK, TYPE_TEXT and SELECT also carry an observed target."""

    CLICK = "CLICK"
    TYPE_TEXT = "TYPE_TEXT"
    SELECT = "SELECT"
    PRESS_ENTER = "PRESS_ENTER"
    SCROLL_DOWN = "SCROLL_DOWN"
    SCROLL_UP = "SCROLL_UP"
    WAIT = "WAIT"
    DONE = "DONE"
    BLOCKED = "BLOCKED"


class JevStop(StrEnum):
    """Why a Jev burst handed control back to the agent."""

    DONE = "done"
    BLOCKED = "blocked"
    NEEDS_INPUT = "needs_input"
    SECRET_WITHHELD = "secret_withheld"  # nosec B105 -- a stop reason, not a credential
    #: Out of budget or making no progress (unchanged, cycling, a page that never settles): the detail says which.
    UNFINISHED = "unfinished"
    COVERED = "covered"
    UNRESPONSIVE = "unresponsive"
    LOADING = "loading"
    NO_PAGE = "no_page"
    USER_MESSAGE = "user_message"
    STOPPED = "stopped"
    GATEWAY = "gateway"
    LOAD_STALLED = "load_stalled"
    FIELD_UNFOCUSED = "field_unfocused"
    TAB_UNAVAILABLE = "tab_unavailable"
    PAGE_SCRIPT_ERROR = "page_script_error"
    #: Jev's own script called a feature this browser engine does not have.
    ENGINE_SCRIPT_ERROR = "engine_script_error"
    #: The next action was final (a submit, a payment, a consent, a send, a delete): the user approves those.
    FINAL_STEP = "final_step"


#: Controls offered to Jev per request, in DOM order within the viewport. Vercel's
#: gateway 503s from ~130 elements; OpenRouter answered 150 in ~350 ms.
JEV_MAX_ELEMENTS = 120
JEV_GATEWAY_TIMEOUT_SECONDS = 8.0
JEV_GATEWAY_MAX_ATTEMPTS = 3
#: How much of the final page's visible text a burst report hands the agent.
JEV_REPORT_PAGE_TEXT_CHARS = 2000
JEV_RECENT_ACTIONS = 10
#: One burst's bounds, from jev-ultrafast: actions, unchanged non-wait actions in a
#: row, and consecutive stale or covered targets before the agent takes over.
JEV_BURST_MAX_ACTIONS = 25
#: Decisions (paid model calls) per burst, as jev-ultrafast bounds them: none may loop unbounded.
JEV_BURST_MAX_DECISIONS = 2 * JEV_BURST_MAX_ACTIONS
JEV_UNCHANGED_LIMIT = 3
JEV_STALE_LIMIT = 3
JEV_COVERED_LIMIT = 2
#: Snapshot reads while a navigation replaces the document; Chrome holds each until the new one commits.
JEV_OBSERVE_ATTEMPTS = 50
#: Longest any one of Jev's CDP calls may take; a page or session that does not answer
#: ends the burst instead of holding it until the task's budget runs out.
JEV_CDP_TIMEOUT_SECONDS = 20.0
#: The longest an explicit WAIT waits for the page to change at all.
JEV_WAIT_SECONDS = 1.0
#: The longest the read after an input waits for its requests to finish and the DOM to go quiet:
#: a page that animates or polls never does.
JEV_SETTLE_MAX_SECONDS = 2.0
#: The longest a read waits for a document still parsing (a script in its head not yet
#: arrived) to fire DOMContentLoaded: the time a site gets to answer before a load is stopped.
JEV_PARSE_WAIT_SECONDS = BROWSER_LOAD_STALL_SECONDS
#: Every published step photo is a JPEG at most this wide, at this quality: Jev captures it so,
#: and a frame that is not (Browser-Use's PNG) is re-encoded once. Measured on 1280x800 pages: 33-46% fewer bytes than full width at
#: q70 (Wikipedia 151 KB to 89 KB, Hacker News 109 KB to 66 KB), body text still legible.
BROWSER_STEP_PHOTO_MAX_WIDTH = 1024
BROWSER_STEP_PHOTO_QUALITY = 60
#: The tiny model writes a value only when no literal from the goal fits; it reads this much page text.
JEV_TEXT_TIMEOUT_SECONDS = 30.0
JEV_TEXT_HEDGE_SECONDS = 6.0
JEV_TEXT_OPENROUTER_KEY_MISSING = (
    "OPENROUTER_API_KEY is not set; Jev decisions and the text model both need it."
)
JEV_PAGE_TEXT_MAX_CHARS = 6000
JEV_TEXT_VALUE_MAX_CHARS = 2000
# Stands in for a value typed into a password field wherever the run's text reaches a person.
JEV_SECRET_MASK = "[hidden]"  # nosec B105 -- the placeholder shown in place of a typed password, not a credential
#: What a step says a password field holds when it is not the secret typed: never its value.
JEV_SECRET_DIFFERS = "a value other than the secret"  # nosec B105 -- report wording, not a credential
#: Why a written value is not typed when it names a secret.
JEV_SECRET_WRITTEN = "The written value names a secret; nothing was typed."  # nosec B105 -- report wording, not a credential
#: Why a value Jev chose or wrote for a field is not typed when it is a secret's name, not its value.
JEV_SECRET_NAME_TYPED = (  # nosec B105 -- report wording, not a credential
    "The value chosen for this field was {name}, the name of a secret this task was given, not its "
    "value; nothing was typed. A secret is typed only from its <secret>name</secret> placeholder."
)
#: Why a jev goal that quotes a secret's name is refused: Jev would type the name itself.
JEV_GOAL_QUOTES_A_NAME = (
    "The goal quotes {names}, the name of a secret this task was given, not its value. "
    "Write it as <secret>name</secret> where it is typed; nothing was done."
)
# Probability mass across a choice question must sum to ~1; the gateway rounds.
JEV_PROBABILITY_SUM_TOLERANCE = 0.02


# The host answers a liveness read inside its own budget, whatever the engine is
# doing, and the client allows it a little more before calling it unanswered.
BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS = 3.0
BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS = 5.0

# How a decision taken on the handoff card reads as the user's message in the
# conversation, so the reply it later voices knows the user changed course.
BROWSER_HANDOFF_CARD_DECISION = "[From the browser handoff card] {decision}"

# ---------------------------------------------------------------------------
# Observability: the reason codes a run's and a host request's wide event carry.
# ---------------------------------------------------------------------------


class HostRequestFailure(StrEnum):
    """Why the browser host refused a request; its request event's reason field."""

    INVALID_HOST_KEY = "invalid_host_key"
    INVALID_SESSION_TOKEN = "invalid_session_token"  # nosec B105 -- a refusal reason, not a credential
    SESSION_NOT_FOUND = "session_not_found"
    AT_CAPACITY = "at_capacity"
    ENGINE_UNRESPONSIVE = "engine_unresponsive"
    ENGINE_REFUSED = "engine_refused"
    DEADLINE_EXCEEDED = "deadline_exceeded"


class HostAdmissionRefusal(StrEnum):
    """Which admission gate turned a session create away."""

    SESSION_CEILING = "session_ceiling"
    MEMORY = "memory"


class EngineExit(StrEnum):
    """How an engine stopped serving: the reason every session on it died."""

    PROCESS_EXITED = "process_exited"
    CONNECTION_CLOSED = "connection_closed"
    STOPPED_ANSWERING = "stopped_answering"


class HostSessionEnd(StrEnum):
    """How a session left the browser host; the operation its wide event carries."""

    DISPOSED = "dispose"
    LEASE_EXPIRED = "lease_expired"
    CONNECTION_LOST = "connection_lost"
    ENGINE_LOST = "engine_lost"


# The header every browser-host REST call carries the shared host key in.
BROWSER_HOST_KEY_HEADER = "X-Host-Key"
# The header a host client sends its own deadline in, so the host finishes or gives
# up inside it instead of working on for a caller that has stopped listening.
BROWSER_HOST_DEADLINE_HEADER = "X-Host-Deadline"


# Browser-Use's own env switches (browser_use/config.py), forced off in every GAIA
# process: the telemetry sends usage to its PostHog, the version check costs a
# PyPI request (up to 3 s) on every run. Cloud sync follows telemetry's value.
BROWSER_USE_PHONE_HOME_OFF: dict[str, str] = {
    "ANONYMIZED_TELEMETRY": "false",
    "BROWSER_USE_VERSION_CHECK": "false",
}

# Browser-Use's own per-event budgets (its TIMEOUT_<Event> overrides), as defaults
# an operator's environment still overrides. They are process-wide: Browser-Use
# creates these events itself, so no budget can be set per session.
BROWSER_USE_EVENT_TIMEOUTS: dict[str, str] = {
    # A first capture of a very long page took 24 to 35 s on Obscura (2026-09-19),
    # past Browser-Use's 15 s.
    "TIMEOUT_ScreenshotEvent": "60",
    # Every step's state read carries that screenshot: its budget plus Browser-Use's
    # own 30 s for the rest of the read.
    "TIMEOUT_BrowserStateRequestEvent": "90",
}
