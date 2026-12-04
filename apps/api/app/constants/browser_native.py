"""Constants of the executor-native browser: the tools the executor drives a page with, and what they say."""

from enum import StrEnum

from app.constants.browser import BROWSER_SESSION_LEASE_RENEW_SECONDS, BrowserSessionStatus


class NativeBrowserTool(StrEnum):
    """The executor's own browser tools."""

    OPEN = "browser_open"
    SNAPSHOT = "browser_snapshot"
    ACT = "browser_act"
    SUBMIT = "browser_submit"
    READ = "browser_read"
    HANDOFF = "browser_handoff"
    CLOSE = "browser_close"


class IrreversibleKind(StrEnum):
    """What a final browser step commits (services/browser/native/irreversible.py decides it)."""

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
#: The final steps no "always allow" waives: browser_submit asks before each one (hil/policy.py).
ALWAYS_ASKED_KINDS: frozenset[IrreversibleKind] = frozenset(
    {IrreversibleKind.PAY, IrreversibleKind.DELETE}
)


#: Every browser tool: a thread holding one of their results drove a browser.
BROWSER_TOOLS: frozenset[str] = frozenset(NativeBrowserTool)
#: The tools whose result ends in the page's snapshot; only the newest stays in the model's context.
SNAPSHOT_TOOLS: frozenset[str] = frozenset(
    {
        NativeBrowserTool.OPEN,
        NativeBrowserTool.SNAPSHOT,
        NativeBrowserTool.ACT,
        NativeBrowserTool.SUBMIT,
    }
)
#: The tools that drive an open browser: bound once browser_open has returned a page, never before.
BROWSER_SESSION_TOOLS: tuple[NativeBrowserTool, ...] = tuple(
    tool for tool in NativeBrowserTool if tool is not NativeBrowserTool.OPEN
)
#: What an older snapshot is rewritten to in the thread; the result's own lines stay around it.
SNAPSHOT_COLLAPSED_STUB = "[older page snapshot removed: only the latest one is current]"
#: Where a snapshot starts in a tool result, so the collapse keeps what the call did and drops the page.
SNAPSHOT_MARKER = "<page>"
SNAPSHOT_END_MARKER = "</page>"

#: A live browser no tool call has touched for this long is released, its logins saved.
BROWSER_NATIVE_IDLE_SECONDS = 15 * 60
#: While the executor waits on the user (an approval, an ask, a handoff) the browser
#: holds its context this long; then it is paused, to be reopened where it was.
BROWSER_NATIVE_AWAIT_USER_SECONDS = 30 * 60
#: How long a paused browser can still be reopened where it was.
BROWSER_NATIVE_PAUSED_SECONDS = 24 * 3600
#: Redis key of a conversation's paused browser.
BROWSER_NATIVE_PAUSED_PREFIX = "browser:native:paused:"
#: Redis key of the set of conversations a user has a live browser in.
BROWSER_NATIVE_USER_PREFIX = "browser:native:user:"
#: Live browsers one user may hold; opening another closes their oldest idle one.
BROWSER_NATIVE_MAX_LIVE_PER_USER = 2
#: Redis lock a user's opens take one at a time, so two chats never both find room under the cap.
BROWSER_NATIVE_OPENING_PREFIX = "browser:native:opening:"
#: The opening lock's lease, renewal and caps: an open (a host context, maybe a pause) takes seconds.
BROWSER_NATIVE_OPENING_LEASE_SECONDS = 30
BROWSER_NATIVE_OPENING_RENEW_SECONDS = 10
BROWSER_NATIVE_OPENING_WAIT_SECONDS = 60
BROWSER_NATIVE_OPENING_MAX_HOLD_SECONDS = 120
#: A record outlives its deadline by this much, so its holder (checking once a lease
#: renewal) always finds it past due and releases it instead of finding it gone.
BROWSER_NATIVE_RELEASE_GRACE_SECONDS = int(3 * BROWSER_SESSION_LEASE_RENEW_SECONDS)
#: The origin of the notice that says a browser closed while no run was reporting.
BROWSER_NATIVE_NOTICE_ORIGIN = "browser"
#: Redis key of a conversation's live browser record.
BROWSER_NATIVE_RECORD_PREFIX = "browser:native:"
#: How much of Browser-Use's element list one snapshot carries.
BROWSER_NATIVE_ELEMENTS_MAX_CHARS = 40_000
#: How much of one field's value a snapshot shows.
BROWSER_NATIVE_FIELD_VALUE_CHARS = 80
#: How many filled fields a snapshot's "Filled now" line names.
BROWSER_NATIVE_MAX_FIELD_VALUES = 40
#: How many tabs a snapshot lists by id.
BROWSER_NATIVE_MAX_TABS = 8

#: Step photos go out at this width (CSS pixels scaled) and JPEG quality. Measured on 1280x800 pages:
#: 33-46% fewer bytes than full width at q70 (Wikipedia 151 KB to 89 KB), body text still legible.
BROWSER_NATIVE_SHOT_WIDTH = 1024
BROWSER_NATIVE_SHOT_QUALITY = 60

#: The plan quota a newly opened browser is charged to; reusing the open one costs nothing.
BROWSER_RATE_LIMIT_FEATURE = "browser_automation"
#: The analytics/metering agent name of the native browser's own model calls (Jev, page reads).
BROWSER_NATIVE_AGENT_NAME = "browser_native"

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
GUESSED_VALUES_HEADER = (
    "Values you guessed (list each one in your final reply as a guess the user should check):"
)
PAGE_CHANGED_STOP = "The page changed after this action, so the remaining {count} were not run."
BROWSER_CLOSED = "Closed the browser."
HANDOFF_ASKED = (
    "The user has the browser now. End this run with outcome ask, telling them in one line "
    "what to do there. Their answer (Done on the card, or a reply) starts your next run on this "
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


class NativeHandoffKind(StrEnum):
    """What a browser_handoff hands the user."""

    SIGN_IN = "sign_in"
    VERIFICATION = "verification"
    PAYMENT = "payment"
    CAPTCHA = "captcha"


class UserOnlyStep(StrEnum):
    """A step only the user may take (services/browser/native/user_only.py decides it)."""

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
#: How many times a run may reach one page state (URL and field values) before it is going in circles.
PAGE_STATE_REVISITS = 3
GOING_IN_CIRCLES = (
    "I'm going in circles on {page}: the browser came back to the same page with the same "
    "values {count} times, so nothing more runs on it in this run. End the run and tell the "
    "user plainly where it is stuck."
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
    #: It waited on the user past BROWSER_NATIVE_AWAIT_USER_SECONDS; it reopens when they answer.
    PAUSED = "paused"
    #: The user opened one browser too many; this, their oldest idle one, made room.
    CAPPED = "capped"
    #: The user's own site failed its open and its retry; the run ended saying so.
    UNREACHABLE = "unreachable"
    #: The run drove it for BROWSER_RUN_CAP_SECONDS; it ended saying what was and was not done.
    OUT_OF_TIME = "out_of_time"


class BrowserOutcome(StrEnum):
    """How a released browser's task stands: what the analytics event says."""

    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PAUSED = "paused"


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
