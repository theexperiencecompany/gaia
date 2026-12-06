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


class BrowserEngine(StrEnum):
    """Which browser binary gaia-browser-host launches behind its CDP plane.

    CHROMIUM is the default headless-shell path. OBSCURA runs the Obscura CDP
    server beside it, a drop-in over the same CDP, selected by BROWSER_ENGINE."""

    CHROMIUM = "chromium"
    OBSCURA = "obscura"


class EngineFailure(StrEnum):
    """How the browser engine under a run failed it, as its host reports it.

    Either one means the live browser's host context is gone; a browser whose
    engine still serves its session was not lost to the engine.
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
    """Lifecycle state of a browser session: working, waiting on the user, then how it ended."""

    RUNNING = "running"
    #: A run ended waiting on the user (an approval, an ask): no run drives the browser now.
    AWAITING_USER = "awaiting_user"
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


# A host session lives on a lease as long as its record: every write of the record holds the
# context for the record's own lifetime, whichever process writes it. This is the lease a new
# session starts on, until its record's first write.
BROWSER_SESSION_LEASE_SECONDS = 90.0
# How often the process holding a browser checks its deadline and whether its context lives.
BROWSER_DEADLINE_CHECK_SECONDS = 30.0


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
# The retention sweep (app/db/retention.py) reclaims it; every use refreshes the clock.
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
#: Longest any one CDP call on a page may take; a page or session that does not answer
#: ends the call (and a Jev burst) instead of holding it until the task's budget runs out.
BROWSER_CDP_TIMEOUT_SECONDS = 20.0
#: The longest an explicit WAIT waits for the page to change at all.
JEV_WAIT_SECONDS = 1.0
#: The longest the read after an input waits for its requests to finish and the DOM to go quiet:
#: a page that animates or polls never does.
JEV_SETTLE_MAX_SECONDS = 2.0
#: The longest a read waits for a document still parsing (a script in its head not yet
#: arrived) to fire DOMContentLoaded: the time a site gets to answer before a load is stopped.
JEV_PARSE_WAIT_SECONDS = BROWSER_LOAD_STALL_SECONDS
#: The tiny model writes a value only when no literal from the goal fits; it reads this much page text.
JEV_TEXT_TIMEOUT_SECONDS = 30.0
JEV_TEXT_HEDGE_SECONDS = 6.0
JEV_TEXT_OPENROUTER_KEY_MISSING = (
    "OPENROUTER_API_KEY is not set; Jev decisions and the text model both need it."
)
JEV_PAGE_TEXT_MAX_CHARS = 6000
JEV_TEXT_VALUE_MAX_CHARS = 2000
# Stands in for a value typed into a password field wherever the run's text reaches a person.
SECRET_MASK = "[hidden]"  # nosec B105 -- the placeholder shown in place of a typed password, not a credential
#: What a step says a password field holds when it is not the secret typed: never its value.
JEV_SECRET_DIFFERS = "a value other than the secret"  # nosec B105 -- report wording, not a credential
#: Why a written value is not typed when it names a secret.
JEV_SECRET_WRITTEN = "The written value names a secret; nothing was typed."  # nosec B105 -- report wording, not a credential
#: Why a value Jev chose or wrote for a field is not typed when it is a secret's name, not its value.
SECRET_NAME_TYPED = (  # nosec B105 -- report wording, not a credential
    "The value chosen for this field was {name}, the name of a secret this task was given, not its "
    "value; nothing was typed. A secret is typed only from its <secret>name</secret> placeholder."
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
#: The push title of a step a background run's browser waits for the user to take.
BROWSER_HANDOFF_PUSH_TITLE = "GAIA needs you in the browser"
#: What every chat app says under a sign-in's ask whose login is kept (the card's login_note).
BROWSER_LOGIN_SAVED_NOTE = (
    "Once you're signed in, I'll save this site's session, encrypted, so I can skip the login "
    "next time. You can remove saved sites anytime in your Browser settings."
)
#: A background run's ask in the user's chat app, one bubble each: the step, where to take it, how to settle it.
BROWSER_LIVE_VIEW_LINE = "Open the live browser: {link}"
#: A reply in the chat app reaches no background run: its live page's Done answers it.
BROWSER_HANDOFF_DONE_ON_PAGE_PROMPT = "Press Done on the live page when you're done, or Stop there."
BROWSER_HANDOFF_ANSWER_IN_CHAT_LINE = "Answer it in GAIA: {link}"
#: Where a followed chat's ask is answered: in a DM the reply reaches the run; a group's
#: ask reaches the requester's DM, so it sends them back to the group that asked.
BROWSER_HANDOFF_DONE_PROMPT = "Reply here when you're done, or tell me to stop."
BROWSER_HANDOFF_ANSWER_PROMPT = "Reply here, or tell me to stop."
BROWSER_HANDOFF_DONE_IN_GROUP_PROMPT = (
    "Press Done on the live page when you're done, or reply in the group that asked."
)
BROWSER_HANDOFF_ANSWER_IN_GROUP_PROMPT = "Reply in the group that asked, or tell me to stop there."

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


# ---------------------------------------------------------------------------
# The executor's browser tools: their names, bounds and what they say
# ---------------------------------------------------------------------------
class BrowserTool(StrEnum):
    """The executor's own browser tools."""

    OPEN = "browser_open"
    SNAPSHOT = "browser_snapshot"
    ACT = "browser_act"
    SUBMIT = "browser_submit"
    READ = "browser_read"
    HANDOFF = "browser_handoff"
    CLOSE = "browser_close"


class IrreversibleKind(StrEnum):
    """What a final browser step commits (services/browser/irreversible.py decides it)."""

    SUBMIT = "submit"
    SEND = "send"
    PAY = "pay"
    AGREE = "agree"
    DELETE = "delete"


class NotFinal(StrEnum):
    """The kind the gate stamps on a browser_submit whose element the rules call harmless: nothing to approve."""

    NOT_FINAL = "not_final"


#: browser_submit's kind as the approval gate stamps it: what the click commits, or not final.
SubmitKind = IrreversibleKind | NotFinal
#: The browser_submit arguments the gate stamps: the final kind of the element it clicks, the terms it accepts.
SUBMIT_KIND_ARGUMENT = "kind"
SUBMIT_TERMS_ARGUMENT = "terms"
#: The host context and the page state (URL, digest of field values) the user was asked on.
SUBMIT_SESSION_ARGUMENT = "session"
SUBMIT_FORM_ARGUMENT = "form"
#: The plain sentence the user reads on a browser_submit approval; wording, never what the click binds to.
SUBMIT_REASON_ARGUMENT = "why"
#: The final steps no "always allow" waives: browser_submit asks before each one (hil/policy.py).
ALWAYS_ASKED_KINDS: frozenset[IrreversibleKind] = frozenset(
    {IrreversibleKind.PAY, IrreversibleKind.DELETE}
)


#: Every browser tool: a thread holding one of their results drove a browser.
BROWSER_TOOLS: frozenset[str] = frozenset(BrowserTool)
#: The tools whose result ends in the page's snapshot; only the newest stays in the model's context.
SNAPSHOT_TOOLS: frozenset[str] = frozenset(
    {
        BrowserTool.OPEN,
        BrowserTool.SNAPSHOT,
        BrowserTool.ACT,
        BrowserTool.SUBMIT,
    }
)
#: The tools that drive an open browser: bound once browser_open has returned a page, never before.
BROWSER_SESSION_TOOLS: tuple[BrowserTool, ...] = tuple(
    tool for tool in BrowserTool if tool is not BrowserTool.OPEN
)
#: What an older snapshot is rewritten to in the thread; the result's own lines stay around it.
SNAPSHOT_COLLAPSED_STUB = "[older page snapshot removed: only the latest one is current]"
#: Where a snapshot starts in a tool result, so the collapse keeps what the call did and drops the page.
SNAPSHOT_MARKER = "<page>"
SNAPSHOT_END_MARKER = "</page>"

#: A live browser no tool call has touched for this long is released, its logins saved.
BROWSER_IDLE_SECONDS = 15 * 60
#: While the executor waits on the user (an approval, an ask, a handoff) the browser
#: holds its context this long; then it is paused, to be reopened where it was.
BROWSER_AWAIT_USER_SECONDS = 30 * 60
#: How long a paused browser can still be reopened where it was.
BROWSER_PAUSED_SECONDS = 24 * 3600
#: Redis key of a conversation's paused browser.
BROWSER_PAUSED_PREFIX = "browser:paused:"
#: Redis key of the set of conversations a user has a live browser in.
BROWSER_USER_PREFIX = "browser:user:"
#: Live browsers one user may hold; opening another closes their oldest idle one.
BROWSER_MAX_LIVE_PER_USER = 2
#: Redis lock a user's opens take one at a time, so two chats never both find room under the cap.
BROWSER_OPENING_PREFIX = "browser:opening:"
#: The opening lock's lease, renewal and caps: an open (a host context, maybe a pause) takes seconds.
BROWSER_OPENING_LEASE_SECONDS = 30
BROWSER_OPENING_RENEW_SECONDS = 10
BROWSER_OPENING_WAIT_SECONDS = 60
BROWSER_OPENING_MAX_HOLD_SECONDS = 120
#: A record outlives its deadline by this much, so its holder (checking every
#: BROWSER_DEADLINE_CHECK_SECONDS) always finds it past due and releases it instead of finding it gone.
BROWSER_RELEASE_GRACE_SECONDS = int(3 * BROWSER_DEADLINE_CHECK_SECONDS)
#: The longest lease a host grants: the longest a record lives, waiting on the user.
BROWSER_SESSION_LEASE_MAX_SECONDS = BROWSER_AWAIT_USER_SECONDS + BROWSER_RELEASE_GRACE_SECONDS
#: The origin of the notice that says a browser closed while no run was reporting.
BROWSER_NOTICE_ORIGIN = "browser"
#: Redis key of a conversation's live browser record.
BROWSER_RECORD_PREFIX = "browser:live:"
#: How much of Browser-Use's element list one snapshot carries.
BROWSER_ELEMENTS_MAX_CHARS = 40_000
#: How much of one field's value a snapshot shows.
BROWSER_FIELD_VALUE_CHARS = 80
#: How many filled fields a snapshot's "Filled now" line names.
BROWSER_MAX_FIELD_VALUES = 40
#: How many tabs a snapshot lists by id.
BROWSER_MAX_TABS = 8

#: Step photos go out at this width (CSS pixels scaled) and JPEG quality. Measured on 1280x800 pages:
#: 33-46% fewer bytes than full width at q70 (Wikipedia 151 KB to 89 KB), body text still legible.
BROWSER_SHOT_WIDTH = 1024
BROWSER_SHOT_QUALITY = 60

#: The plan quota a newly opened browser is charged to; reusing the open one costs nothing.
BROWSER_RATE_LIMIT_FEATURE = "browser_automation"
#: The analytics/metering agent name of the browser's own model calls (Jev, page reads).
BROWSER_AGENT_NAME = "browser"

#: What the tools tell the executor, one name per outcome.
NO_BROWSER_OPEN = "No browser is open in this conversation. Call browser_open(url) first."
NO_SNAPSHOT_YET = (
    "Element numbers come from a snapshot this browser has not taken yet (it was reopened). "
    "Call browser_snapshot, then act on its numbers."
)
UNKNOWN_ELEMENT = "There is no element [{index}] on the page now. Take a fresh browser_snapshot."
IRREVERSIBLE_REFUSED = (
    "[{index}] ({label}) is a final {kind} step: it was not clicked, and nothing after it ran. "
    "Make sure every field is right, then call browser_submit(index={index}, label={label!r}, "
    "site=..., why=...) to ask the user before it happens."
)
SUBMIT_NOT_FOUND = (
    "This browser was reattached and {count} elements on {site} read {label!r} now, not one: "
    "nothing was clicked. Take a fresh snapshot and ask again with its number."
)
SUBMIT_LABEL_CHANGED = (
    "[{index}] now reads {actual!r}, not {label!r}: the page changed since this was approved, "
    "so nothing was clicked. Take a fresh snapshot and ask again."
)
SUBMIT_SITE_CHANGED = (
    "The browser is on {actual!r}, not {site!r}: nothing was clicked. Take a fresh snapshot "
    "and ask again with the site it shows."
)
UNSAFE_URL = "I can't open {url}: {error}. Only public http(s) sites are reachable."
PRIVATE_HOST_REFUSED = (
    "Not opened: {host} resolves to {address}, a private address (a local network, VPN or "
    "tailnet) the browser cannot reach. Only public sites are reachable: tell the user the "
    "browser cannot open {host}, and do not retry it."
)
GUESSED_VALUES_HEADER = (
    "Values you guessed (list each one in your final reply as a guess the user should check):"
)
PAGE_CHANGED_STOP = "The page changed after this action, so the remaining {count} were not run."
BROWSER_CLOSED = "Closed the browser."
#: Follows a final click that went through: the user's goal may be met, and nothing past it was asked.
SUBMIT_DONE_CHECK = (
    "That click was the final step the user approved. If the page now shows what they asked "
    "for done, call browser_close and report it: take no other action the page offers next "
    "(a download, a PDF, a receipt, a share, another order) unless the user asked for it."
)
HANDOFF_ASKED = (
    "The user has the browser now. End this run with ask_user, asking them in one line to "
    "do it there. Their answer (Done on the card, or a reply) starts your next run on this "
    "same browser: take a browser_snapshot first, the page may have changed."
)
SECRETS_NOT_HELD = (
    "{names} cannot be typed: this browser reconnected on another server, which keeps no "
    "secret values. Pass the secrets again in this call's secrets, then retry; nothing was typed."
)
SECRETS_UNKNOWN = "{names} names no secret you gave this browser; nothing was typed."
BROWSER_RESUMED = (
    "This browser was paused while it waited on the user and is reopened on {url}, its "
    "fields re-filled ({filled}). Take a browser_snapshot before acting: element numbers are new."
)
BROWSER_RESUMED_NOTHING_FILLED = "none"
BROWSER_RESUMED_PASSWORDS = "; type any password again, it is never kept"
OPENING_BUSY = "Another of your browsers is still opening; try again in a moment."
TOO_MANY_BROWSERS = "You already have {limit} browsers working in other chats; one must finish before another opens."
PAGE_NOT_READ = "The page could not be read: {error}"


class HandoffKind(StrEnum):
    """What a browser_handoff hands the user."""

    SIGN_IN = "sign_in"
    VERIFICATION = "verification"
    PAYMENT = "payment"
    CAPTCHA = "captcha"


class UserOnlyStep(StrEnum):
    """A step only the user may take (services/browser/user_only.py decides it)."""

    #: A CAPTCHA or "I'm not a robot" check: proving they are human is theirs to do.
    HUMAN_CHECK = "human_check"
    #: The browser's own security warning (a certificate error, Safe Browsing): never clicked through.
    SECURITY_WARNING = "security_warning"
    #: A username or password typed from a guess: a sign-in is the user's, or uses what they gave.
    GUESSED_SIGN_IN = "guessed_sign_in"
    #: A secret typed again after the site refused it: the user checks their password.
    REFUSED_SECRET = "refused_secret"  # nosec B105 -- a step name, not a credential
    #: A one-time code the user never gave: only they have it.
    ONE_TIME_CODE = "one_time_code"


#: What browser_act says of a step it refused as the user's own, and nothing after it ran.
USER_ONLY_REFUSED: dict[UserOnlyStep, str] = {
    UserOnlyStep.HUMAN_CHECK: (
        "[{index}] ({label}) is a human check (a CAPTCHA): it was not touched, and nothing "
        "after it ran. Never solve one: call browser_handoff(kind='captcha', "
        "mode='take_over') so the user completes it on the live page."
    ),
    UserOnlyStep.SECURITY_WARNING: (
        "This page is the browser's own security warning ({error}): nothing on it was "
        "touched, and nothing after it ran. Never proceed past it. End the run and tell the "
        "user plainly that the site failed the browser's security check, quoting {error}."
    ),
    UserOnlyStep.REFUSED_SECRET: (
        "The site refused that password once already: [{index}] ({label}) was not typed, and "
        "nothing after it ran. Never retry it. End the run telling the user plainly that the "
        "site said the sign-in failed, or call browser_handoff(kind='sign_in', "
        "mode='take_over') so they sign in themselves."
    ),
    UserOnlyStep.ONE_TIME_CODE: (
        "[{index}] ({label}) takes a one-time code, and the user never gave this one: nothing "
        "was typed, and nothing after it ran. Never guess a code: call "
        "browser_handoff(kind='verification', mode='take_over') so they type it, or ask "
        "them for it."
    ),
    UserOnlyStep.GUESSED_SIGN_IN: (
        "[{index}] ({label}) is a sign-in field and the value was a guess: nothing was typed, "
        "and nothing after it ran. Never guess an account: type only what the user gave, or "
        "call browser_handoff(kind='sign_in', mode='take_over') so they sign in themselves."
    ),
}
#: The user-only steps a run cannot go past until the user acts: run again unattended, it stops there again.
USER_ONLY_WAITS: frozenset[UserOnlyStep] = frozenset(
    {
        UserOnlyStep.HUMAN_CHECK,
        UserOnlyStep.GUESSED_SIGN_IN,
        UserOnlyStep.REFUSED_SECRET,
        UserOnlyStep.ONE_TIME_CODE,
    }
)
#: What an unattended run is told of a site a user-only step there still waits on; nothing was opened.
SITE_WAITS_ON_USER = (
    "Not started: an earlier browser run with nobody watching stopped on {site} at a step only "
    "the user can do (a sign-in, a bot check or a one-time code), and they have not done it "
    "yet. Nothing has changed since: no new login for {site} was saved, so this run would stop "
    "the same way. Nothing was opened. Do not retry it, and do not ask the user about it: they "
    "were asked when that run stopped. Call finish_task with nothing_for_user true, its result "
    "noting that this waits on them finishing that step on {site}."
)
#: The goal browser_act hands Jev for a form's fields: the opening, then each field, joined.
FORM_GOAL_OPENING = "Fill only these fields, then stop: "
FORM_GOAL_TYPE = 'type "{value}" into "{label}"'
FORM_GOAL_CHOOSE = 'choose "{value}" in "{label}"'
FORM_GOAL_JOIN = "; "
FORM_GOAL_END = "."
#: What browser_open says of a browser already on its URL: nothing reloaded, its fields kept.
ALREADY_ON_PAGE = (
    "The browser is already on {url}; it was not reloaded, so what its fields hold is kept."
)
#: What browser_act adds when a click or Enter left the page where it was and the page's own
#: validation holds fields: what blocks the step, so the next move fills them (a marked guess).
PAGE_HELD = (
    "The page did not move: {fields}. Fill each with the user's value or your best guess"
    " (guessed=true) and go on; the submit's approval names every guess."
)
#: How one held field reads in PAGE_HELD: required and empty, or the page's own message.
PAGE_HELD_MISSING = "required field {label} is empty"
PAGE_HELD_INVALID = "{label}: {message}"
#: How many of a run's browser tool results its wide event keeps, newest last.
BROWSER_LOGGED_RESULTS = 40


class StepOutcome(StrEnum):
    """What ended one browser tool call, logged on its wide event in place of the page's text."""

    DONE = "done"
    SNAPSHOT = "snapshot"
    PAGE_CHANGED = "page_changed"
    HELD = "held"
    CIRCLING = "circling"
    FAILED = "failed"
    UNRUNNABLE = "unrunnable"
    IRREVERSIBLE_REFUSED = "irreversible_refused"
    USER_ONLY_REFUSED = "user_only_refused"
    DETOUR_REFUSED = "detour_refused"
    ALREADY_ON_PAGE = "already_on_page"
    NOT_REACHED = "not_reached"
    APPROVAL_NO_LONGER_HOLDS = "approval_no_longer_holds"


#: How many times a run may reach one page state (URL and field values) before it is going in circles.
PAGE_STATE_REVISITS = 3
GOING_IN_CIRCLES = (
    "I'm going in circles on {page}: the browser came back to the same page with the same "
    "values {count} times, so nothing more runs on it in this run; the run ends here and the "
    "user is told where it stands."
)
#: What a run that went in circles answers the user: where it is stuck and what it did.
GOING_IN_CIRCLES_ENDED = (
    "I'm going in circles on {page}: the browser came back to the same page with the same "
    "values {count} times, so I stopped there. Done: {done}."
)
#: What a security warning is called when its page shows no error code.
SECURITY_WARNING_UNNAMED = "an untrusted connection"
#: The HTTP status from which a page that loaded is the server failing (5xx): not reached.
SERVER_ERROR_STATUS = 500
#: What a run answers once the user's own site failed its open and its retry; it ends there.
UNREACHABLE = "I couldn't reach {host}: {error}"
#: What browser_open and a navigate step say of a site the user never gave, once theirs is unreachable.
DETOUR_REFUSED = (
    "Not opened: {url}. The user's own site could not be reached, so this run opens no site "
    "they did not give; it ends by telling them so."
)
#: How long one executor run may drive the browser before it stops and says where it got to.
BROWSER_RUN_CAP_SECONDS = 600
#: What a run answers when it reaches its cap: what it did, and that the task is not finished.
OUT_OF_TIME = (
    "I stopped after {minutes} minutes in the browser on {task}. Done: {done}. "
    "Not done: {task} is not finished."
)
OUT_OF_TIME_NOTHING_DONE = "nothing yet"
#: How many of the browser's last steps OUT_OF_TIME names.
OUT_OF_TIME_STEPS_SHOWN = 5


class BrowserEnd(StrEnum):
    """Why a live browser was released: the one reason its result card, history and analytics carry."""

    CLOSED = "closed"
    RUN_FAILED = "run_failed"
    STOPPED = "stopped"
    IDLE = "idle"
    HOST_GONE = "host_gone"
    #: It waited on the user past BROWSER_AWAIT_USER_SECONDS; it reopens when they answer.
    PAUSED = "paused"
    #: The user opened one browser too many; this, their oldest idle one, made room.
    CAPPED = "capped"
    #: The user's own site failed its open and its retry; the run ended saying so.
    UNREACHABLE = "unreachable"
    #: The run drove it for BROWSER_RUN_CAP_SECONDS; it ended saying what was and was not done.
    OUT_OF_TIME = "out_of_time"
    #: The run came back to one page state too often; it ended saying where it stands.
    GOING_IN_CIRCLES = "going_in_circles"


class BrowserOutcome(StrEnum):
    """How a released browser's task stands: what the analytics event says."""

    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"


#: How a browser was released while a step only the user can take still waited on them.
BROWSER_ENDS_WAITING_ON_USER: frozenset[BrowserEnd] = frozenset({BrowserEnd.PAUSED})
BROWSER_END_OUTCOME: dict[BrowserEnd, BrowserOutcome] = {
    BrowserEnd.CLOSED: BrowserOutcome.COMPLETED,
    BrowserEnd.RUN_FAILED: BrowserOutcome.FAILED,
    BrowserEnd.STOPPED: BrowserOutcome.CANCELLED,
    BrowserEnd.IDLE: BrowserOutcome.CANCELLED,
    BrowserEnd.HOST_GONE: BrowserOutcome.FAILED,
    BrowserEnd.PAUSED: BrowserOutcome.PAUSED,
    BrowserEnd.CAPPED: BrowserOutcome.CANCELLED,
    BrowserEnd.UNREACHABLE: BrowserOutcome.FAILED,
    BrowserEnd.OUT_OF_TIME: BrowserOutcome.CANCELLED,
    BrowserEnd.GOING_IN_CIRCLES: BrowserOutcome.FAILED,
}
#: The result card's status for each outcome. Shipped clients know only these statuses,
#: so a paused browser's card reads stopped and its summary says it reopens.
BROWSER_OUTCOME_STATUS: dict[BrowserOutcome, BrowserSessionStatus] = {
    BrowserOutcome.COMPLETED: BrowserSessionStatus.COMPLETED,
    BrowserOutcome.FAILED: BrowserSessionStatus.FAILED,
    BrowserOutcome.CANCELLED: BrowserSessionStatus.CANCELLED,
    BrowserOutcome.PAUSED: BrowserSessionStatus.CANCELLED,
}
#: What the result card says of an ending the executor did not summarise itself.
BROWSER_END_SUMMARY: dict[BrowserEnd, str] = {
    BrowserEnd.RUN_FAILED: "The browser closed: the task stopped on an error.",
    BrowserEnd.STOPPED: "Stopped the browser.",
    BrowserEnd.IDLE: "Closed the browser: nothing used it for a while.",
    BrowserEnd.HOST_GONE: "The browser closed on its own.",
    BrowserEnd.PAUSED: "Paused the browser while it waits on you; it reopens on the same page when you answer.",
    BrowserEnd.CAPPED: "Closed this browser to make room for a new one.",
}
