"""Constants of the executor-native browser: the tools the executor drives a page with, and what they say."""

from enum import StrEnum


class NativeBrowserTool(StrEnum):
    """The executor's own browser tools."""

    OPEN = "browser_open"
    SNAPSHOT = "browser_snapshot"
    ACT = "browser_act"
    SUBMIT = "browser_submit"
    FILL = "browser_fill"
    READ = "browser_read"
    HANDOFF = "browser_handoff"
    CLOSE = "browser_close"


#: The tools whose result ends in the page's snapshot; only the newest stays in the model's context.
SNAPSHOT_TOOLS: frozenset[str] = frozenset(
    {
        NativeBrowserTool.OPEN,
        NativeBrowserTool.SNAPSHOT,
        NativeBrowserTool.ACT,
        NativeBrowserTool.SUBMIT,
        NativeBrowserTool.FILL,
        NativeBrowserTool.HANDOFF,
    }
)
#: What an older snapshot is replaced by in the model's request; the result's first line stays above it.
SNAPSHOT_COLLAPSED_STUB = "[older page snapshot removed: only the latest one is current]"
#: Where a snapshot starts in a tool result, so the collapse keeps what the call did and drops the page.
SNAPSHOT_MARKER = "<page>"
SNAPSHOT_END_MARKER = "</page>"

#: A live browser no tool call has touched for this long is released, its logins saved.
BROWSER_NATIVE_IDLE_SECONDS = 15 * 60
#: Redis key of a conversation's live browser record.
BROWSER_NATIVE_RECORD_PREFIX = "browser:native:"
#: How much of Browser-Use's element list one snapshot carries.
BROWSER_NATIVE_ELEMENTS_MAX_CHARS = 40_000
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
    "why=...) to ask the user before it happens."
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
HANDOFF_COMPLETED = "The user finished the step in the live browser."
HANDOFF_COMPLETED_WITH_NOTE = "The user finished the step and said: {note}"
HANDOFF_NOT_COMPLETED = "The handoff ended without the user finishing it ({status})."
HANDOFF_REDIRECTED = "The user skipped this step and asked for this instead: {note}"
HANDOFF_STOPPED = (
    "The user stopped this browser task. Call browser_close and do not carry on with it."
)
PAGE_NOT_READ = "The page could not be read: {error}"


class NativeHandoffKind(StrEnum):
    """What a browser_handoff hands the user."""

    SIGN_IN = "sign_in"
    VERIFICATION = "verification"
    PAYMENT = "payment"
