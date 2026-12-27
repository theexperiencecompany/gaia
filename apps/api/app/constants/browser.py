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

from enum import Enum, IntEnum, StrEnum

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


class BrowserProvider(StrEnum):
    """Where a browser runs. Each job that opens one has its own setting, so each moves alone."""

    #: On our own servers.
    LOCAL = "local"
    #: On Cloudflare: Browser Run for renders and crawls, Containers for live browsers.
    CLOUDFLARE = "cloudflare"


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
# SSE card-event key (must match tool_fields in chat_models.py and the frontend CARD_RENDERERS registration).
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
# Where Linux keeps files in memory. Chrome's drawing thread writes every session's pictures to shared
# files, so on a disk one slow write froze every live view at once (681 ms measured).
BROWSER_SHARED_MEMORY_DIR = "/dev/shm"  # nosec B108 -- only mkdtemp makes names in it
# Six live views used 0.7 GB of it. Docker's default is 64 MB, which Chrome would fill and crash.
BROWSER_SHARED_MEMORY_MIN_MB = 2048
# How long a page gets to react to an action or a load before its processes are stopped.
BROWSER_SLEEP_QUIET_SECONDS = 0.5
# How often a session in use is asked whether it still is: a page only read sleeps this soon after.
BROWSER_SLEEP_IN_USE_CHECK_SECONDS = 0.1
# How long a request still in flight holds a page awake after its last action: some always hold one open.
BROWSER_SLEEP_LOADING_SECONDS = 10.0
# How long a session's known page processes are trusted when no frame is seen changing: a frame
# nested inside another site's frame changes unseen, and only stays awake until the next lookup.
BROWSER_SLEEP_PROCESSES_SECONDS = 60.0
# A page that crashes again this soon after being reopened is left blank instead.
BROWSER_CRASH_LOOP_SECONDS = 60.0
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
# What a code was minted for, kept past the code itself so a lapsed link can say what it waited on.
BROWSER_LIVE_CODE_LAPSED_PREFIX = "browser:livecode:lapsed:"
# Pub/sub channel a revoked code is announced on, so a socket it opened closes at once.
BROWSER_LIVE_CODE_REVOKED_PREFIX = "browser:livecode:revoked:"

# Replay: a short code maps to a finished session's frames, so the recap link
# ({FRONTEND_URL}{BROWSER_RECAP_PATH}) plays every step back on the web app.
# Longer-lived than the live code — a recap should still open days later.
BROWSER_RECAP_PATH = "/recap/{code}"
BROWSER_REPLAY_CODE_KEY_PREFIX = "browser:replay:"
BROWSER_REPLAY_CODE_TTL_SECONDS = 7 * 24 * 3600
# Bytes of entropy for the code (token_urlsafe → ~1.3 chars/byte, so ~12 chars).
BROWSER_LIVE_CODE_ENTROPY_BYTES = 9
#: The header a phone without GAIA's app names itself in: a secret it made and keeps (phone_check.py).
BROWSER_PHONE_HEADER = "X-GAIA-Phone"
BROWSER_PHONE_SECRET_MIN_CHARS = 32
#: The number an unknown phone shows, and how long its login waits for the user to send it to GAIA.
BROWSER_PHONE_CHECK_PREFIX = "browser:phonecheck:"
BROWSER_PHONE_CHECK_SECONDS = 10 * 60
#: How many numbers one user may send in this long: read off a phone it is one, guessed it is thousands.
BROWSER_PHONE_CHECK_TRIES_PREFIX = "browser:phonecheck:tries:"
BROWSER_PHONE_CHECK_TRIES = 10
BROWSER_PHONE_CHECK_TRIES_SECONDS = 60 * 60
#: The phones a user proved theirs, each known until it signed nothing in for this long.
BROWSER_PHONE_KNOWN_PREFIX = "browser:phoneknown:"
BROWSER_PHONE_KNOWN_SECONDS = 180 * 24 * 60 * 60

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

# What Cloudflare and AWS WAF give a browser that passed their check. Only these two: the
# cookies of other checks (datadome, _abck) mark a refused visitor just as they do a passed one.
BROWSER_CLEARANCE_COOKIES = frozenset({"cf_clearance", "aws-waf-token"})
BROWSER_CLEARANCE_KEY_PREFIX = "browser:clearance:"
BROWSER_CLEARANCE_TTL_SECONDS = 30 * 24 * 3600

# Saved-site session data (browser_profiles) auto-expires this long after last use.
# The retention sweep (app/db/retention.py) reclaims it; every use refreshes the clock.
BROWSER_PROFILE_TTL_DAYS = 90
BROWSER_PROFILE_TTL_SECONDS = BROWSER_PROFILE_TTL_DAYS * 24 * 3600

# Why a button's decision on a handoff was refused: the web card's, or the bot live-view page's.
BROWSER_HANDOFF_NOT_OWNED_DETAIL = "Not authorized to resolve this handoff"
BROWSER_HANDOFF_GONE_DETAIL = "Handoff not found or expired"
BROWSER_LOGIN_KEPT_DETAIL = (
    "GAIA's browser had already closed. Your sign-in is saved, so just ask GAIA again."
)
BROWSER_LIVE_VIEW_NOT_WAITING_DETAIL = "This live view is no longer waiting"


# Desktop viewport (the ~800x600 CDP default collapses sites to mobile layout). The live
# view caps its stream at this same size (screencast.py imports it): wider only buys a
# downscaled stream, a takeover coordinate mismatch and bigger vision payloads.
BROWSER_VIEWPORT_WIDTH = 1280
BROWSER_VIEWPORT_HEIGHT = 800
#: The screen GAIA's windows stand on.
BROWSER_SCREEN_WIDTH = 1920
BROWSER_SCREEN_HEIGHT = 1080
#: The narrowest and widest side a viewer may size the page to while the user drives it (page_fit.py).
BROWSER_FIT_MIN_PX = 240
BROWSER_FIT_MAX_PX = 1600
#: The most device pixels a CSS pixel is drawn with for a viewer: a phone's own, or small text looks soft on it.
BROWSER_FIT_MAX_SCALE = 3.0
#: What a build without the virtual screens of sharp_windows.py draws everything at. A power of two:
#: at 3, sites read a devicePixelRatio of 1.0000000298, which no real browser has.
BROWSER_FIT_FIXED_SCALE = 2.0


# Stands in for a value typed into a password field wherever the run's text reaches a person.
SECRET_MASK = "[hidden]"  # nosec B105 -- the placeholder shown in place of a typed password, not a credential


# The host answers a liveness read inside its own budget, whatever the engine is
# doing, and the client allows it a little more before calling it unanswered.
BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS = 3.0
BROWSER_ENGINE_PROBE_TIMEOUT_SECONDS = 5.0


class LiveViewCloseCode(IntEnum):
    """Live-view and CDP socket close codes GAIA sends; the web reads them from the API types."""

    #: The session, or the link that opened it, is over: a viewer must not redial.
    SESSION_GONE = 4404
    #: The link lapsed while its step still waits on the user: the page offers to ask GAIA for a new one.
    LINK_LAPSED = 4410


# How a decision taken on the handoff card reads as the user's message in the
# conversation, so the reply it later voices knows the user changed course.
BROWSER_HANDOFF_CARD_DECISION = "[From the browser handoff card] {decision}"
# What Reopen on a lapsed live page says in the conversation as the user.
BROWSER_REOPEN_REQUEST = (
    "[From the browser live page] The link expired before I finished that step. Reopen the "
    "browser on the same page and hand me the same step again with a new link."
)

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
    PYTHON = "browser_python"
    SUBMIT = "browser_submit"
    HANDOFF = "browser_handoff"
    CLOSE = "browser_close"


class IrreversibleKind(StrEnum):
    """What a final browser step commits (browser_host/irreversible.py decides it)."""

    SUBMIT = "submit"
    SEND = "send"
    PAY = "pay"
    AGREE = "agree"
    DELETE = "delete"


#: The browser_submit arguments the gate stamps from the host's record of the stop: the final
#: kind it takes, the step and the site the user is asked about, and the host context.
SUBMIT_KIND_ARGUMENT = "kind"
SUBMIT_STEP_ARGUMENT = "step"
SUBMIT_SITE_ARGUMENT = "site"
SUBMIT_SESSION_ARGUMENT = "session"
#: The host refusal browser_submit approves: it binds the approval to exactly one stopped step.
SUBMIT_REFUSAL_ARGUMENT = "refusal_id"
#: The plain sentence the user reads on a browser_submit approval; wording, never what the click binds to.
SUBMIT_REASON_ARGUMENT = "why"
#: The final steps no "always allow" waives: browser_submit asks before each one (hil/policy.py).
ALWAYS_ASKED_KINDS: frozenset[IrreversibleKind] = frozenset(
    {IrreversibleKind.PAY, IrreversibleKind.DELETE}
)


#: Every browser tool: a thread holding one of their results drove a browser.
BROWSER_TOOLS: frozenset[str] = frozenset(BrowserTool)
#: The tools that drive an open browser: bound once browser_open has returned a page, never before.
BROWSER_SESSION_TOOLS: tuple[BrowserTool, ...] = tuple(
    tool for tool in BrowserTool if tool is not BrowserTool.OPEN
)

#: A live browser no tool call has touched for this long is released, its logins saved.
BROWSER_IDLE_SECONDS = 15 * 60
#: While the executor waits on the user (an approval, an ask, a handoff) the browser
#: holds its context this long; then it is paused, to be reopened where it was.
BROWSER_AWAIT_USER_SECONDS = 30 * 60
#: How long the user's approval of a step a pause released stands on the reopened page.
BROWSER_CARRIED_APPROVAL_SECONDS = 5 * 60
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
#: How long the sandbox's runner outlives its last cell: past the longest a live browser waits
#: untouched and its release, since the page closes with the runner and a pause must still read it.
BROWSER_RUNNER_IDLE_SECONDS = (
    max(BROWSER_IDLE_SECONDS, BROWSER_AWAIT_USER_SECONDS) + BROWSER_RELEASE_GRACE_SECONDS
)
#: The longest lease a host grants: the longest a record lives, waiting on the user.
BROWSER_SESSION_LEASE_MAX_SECONDS = BROWSER_AWAIT_USER_SECONDS + BROWSER_RELEASE_GRACE_SECONDS
#: The origin of the notice that says a browser closed while no run was reporting.
BROWSER_NOTICE_ORIGIN = "browser"
#: Redis key of a conversation's live browser record.
#: v2: a record from before browser-use 1.0 names tools it no longer has; it lapses unread.
BROWSER_RECORD_PREFIX = "browser:live:v2:"

#: Step photos go out at this width (CSS pixels scaled) and JPEG quality. Measured on 1280x800 pages:
#: 33-46% fewer bytes than full width at q70 (Wikipedia 151 KB to 89 KB), body text still legible.
BROWSER_SHOT_WIDTH = 1024
BROWSER_SHOT_QUALITY = 60
#: How long the judge may take to call held page JavaScript harmless or final.
BROWSER_PAGE_CHECK_TIMEOUT_SECONDS = 20.0

#: The plan quota a newly opened browser is charged to; reusing the open one costs nothing.
BROWSER_RATE_LIMIT_FEATURE = "browser_automation"
#: The label of the browser's one model call: the check of page JavaScript the gate held.
BROWSER_PAGE_CHECK_LABEL = "browser_page_check"

#: What the tools tell the executor, one name per outcome.
NO_BROWSER_OPEN = "No browser is open in this conversation. Call browser_open(url) first."
UNSAFE_URL = "I can't open {url}: {error}. Only public http(s) sites are reachable."
BROWSER_CLOSED = "Closed the browser."
#: Follows a final click that went through: the user's goal may be met, and nothing past it was asked.
SUBMIT_APPROVED = (
    "The user approved it. Repeat exactly the step that stopped, in browser_python: it goes "
    "through once. If the page then shows what they asked for done, call browser_close and "
    "report it: take no other action the page offers next unless the user asked for it."
)
#: What a browser tool answers when the live browser's record moved on under it.
BROWSER_RECORD_STALE = (
    "This browser changed or closed elsewhere since this call began (the user acted on it,"
    " or another run did). Read the page again before acting."
)
SECRET_NOT_HELD = (  # nosec B105 -- report wording, not a credential
    "{name} cannot be typed: this browser reconnected on another server, which keeps no "
    "secret values. Pass it again in browser_open's secrets, then retry; nothing was typed."
)
SECRET_UNKNOWN = "{name} names no secret you gave this browser; nothing was typed."  # nosec B105 -- report wording, not a credential
SECRET_OFF_SITE = (  # nosec B105 -- report wording, not a credential
    "{name} is only typed on {site} over https; the focused field is not there."
)
SECRET_FIELD_SHOWS_IT = (  # nosec B105 -- report wording, not a credential
    "{name} is only typed into a password or one-time-code field; the focused field is neither."
)
SUBMIT_NOT_PERMITTABLE = (
    "That stop cannot be let through: it is a step only the user may take, or it is no "
    "longer held (it expired, or went through already). Run the step again to see where it stands."
)
HANDOFF_ASKED = (
    "The user has the browser now, and this chat already shows them the button that opens it. "
    "End this run with ask_user, asking them in one line to do it with that button. Never give "
    "them the site's address: signing in there signs in their own browser, not this one. Their answer (Done on the card, or a reply) starts your next run on this "
    "same browser: read the page first, it may have changed."
)
BROWSER_RESUMED = (
    "This browser was paused while it waited on the user and is reopened on {url}, its "
    "fields re-filled ({filled}). Read the page before acting."
)
BROWSER_RESUMED_NOTHING_FILLED = "none"
BROWSER_RESUMED_PASSWORDS = "; type any password again, it is never kept"
OPENING_BUSY = "Another of your browsers is still opening; try again in a moment."
TOO_MANY_BROWSERS = "You already have {limit} browsers working in other chats; one must finish before another opens."


class HandoffKind(StrEnum):
    """What a browser_handoff hands the user."""

    SIGN_IN = "sign_in"
    VERIFICATION = "verification"
    PAYMENT = "payment"
    CAPTCHA = "captcha"


class UserOnlyStep(StrEnum):
    """A step only the user may take (browser_host/user_only.py decides it)."""

    #: A CAPTCHA or "I'm not a robot" check: proving they are human is theirs to do.
    HUMAN_CHECK = "human_check"
    #: The browser's own security warning (a certificate error, Safe Browsing): never clicked through.
    SECURITY_WARNING = "security_warning"
    #: A password field: typed only from a secret the user gave (type_secret).
    PASSWORD_FIELD = "password_field"  # nosec B105 -- a step name, not a credential
    #: A one-time-code field: typed only from a secret or words the user gave.
    ONE_TIME_CODE = "one_time_code"


#: What browser_python says of a step the gate refused as the user's own; {summary} is the gate's own words.
#: How browser_python names a step stopped for the user's approval; browser_submit's docs quote it.
BROWSER_APPROVAL_STOP = "Stopped before a final step"
#: What the executor reads when a cell stops for the user's approval.
BROWSER_STOPPED_FOR_APPROVAL = (
    BROWSER_APPROVAL_STOP + ": {summary}. It needs the user's approval: call {submit}, "
    "then repeat exactly this step."
)
#: What the executor reads when the step stopped is one the user approved before the browser paused.
BROWSER_APPROVAL_CARRIED = (
    BROWSER_APPROVAL_STOP + ": {summary}. The user approved it before the browser paused, so "
    "it is let through now: repeat exactly this step."
)
#: What the executor reads when the gate refused a step outright.
BROWSER_STEP_REFUSED = "Refused: {summary}"
#: The longest stop summary the gate keeps: page text names the step, it never carries the page.
BROWSER_REFUSAL_SUMMARY_MAX_CHARS = 200

USER_ONLY_REFUSED: dict[UserOnlyStep, str] = {
    UserOnlyStep.HUMAN_CHECK: (
        "Stopped: {summary} is a human check (a CAPTCHA), and it was not touched. Never solve "
        "one: call browser_handoff(kind='captcha', mode='take_over') so the user completes it "
        "on the live page."
    ),
    UserOnlyStep.SECURITY_WARNING: (
        "Stopped: this page is the browser's own security warning, and nothing on it was "
        "touched. Never proceed past it. End the run and tell the user plainly that the site "
        "failed the browser's security check."
    ),
    UserOnlyStep.PASSWORD_FIELD: (
        "Stopped: {summary}. A password field takes only a secret the user gave: focus it and "
        "call type_secret(name), or call browser_handoff(kind='sign_in', mode='take_over') so "
        "they sign in themselves. Never guess a password."
    ),
    UserOnlyStep.ONE_TIME_CODE: (
        "Stopped: {summary}. A one-time-code field takes only a code the user gave: ask them "
        "for it, or call browser_handoff(kind='verification', mode='take_over') so they type "
        "it. Never guess a code."
    ),
}
#: The user-only steps a run cannot go past until the user acts: run again unattended, it stops there again.
USER_ONLY_WAITS: frozenset[UserOnlyStep] = frozenset(
    {
        UserOnlyStep.HUMAN_CHECK,
        UserOnlyStep.PASSWORD_FIELD,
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
#: What a page that showed the browser's own error page with no code is said to have hit.
SECURITY_WARNING_UNNAMED = "an untrusted connection"
#: The inert page a new browser opens on, the one non-web URL the host itself opens.
BROWSER_BLANK_URL = "about:blank"
#: The HTTP status from which a page that loaded is the server failing (5xx): not reached.
SERVER_ERROR_STATUS = 500
#: What a run answers once the user's own site failed its open and its retry; it ends there.
UNREACHABLE = "I couldn't reach {host}: {error}"
#: What browser_open says of a browser already on its URL: nothing reloaded, its fields kept.
ALREADY_ON_PAGE = (
    "The browser is already on {url}; it was not reloaded, so what its fields hold is kept."
)
#: How many of a run's browser tool results its wide event keeps, newest last.
BROWSER_LOGGED_RESULTS = 40
#: How many page scripts found harmless a browser remembers, newest last, to let through unjudged.
BROWSER_HARMLESS_KEPT = 64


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
    #: The user's own site could not be reached; no longer ended on, kept for stored history.
    UNREACHABLE = "unreachable"
    #: The run drove it for BROWSER_RUN_CAP_SECONDS; it ended saying what was and was not done.
    OUT_OF_TIME = "out_of_time"
    #: The run came back to one page state too often; no longer ended on, kept for stored history.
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
