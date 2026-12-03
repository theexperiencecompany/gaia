"""The Android bridge capability catalog v1 — the single source of truth.

Every capability the GAIA Android app exposes is described here once: the 38 MCP
tools on the "android" server, the two non-tool grants (`shell`, `sms.otp`), and
the 12 event types. The API's grants gate, the event subscription and the Android
app all read this catalog, so a new grant is a change here plus a regeneration of
the app's generated JSON (`mise android:capabilities`) — never a second list.

This module lives in the shared library and must never import `app.*`; the API
imports it the other way round.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal, TypedDict

SERVER_KEY: Final[str] = "android"
CATALOG_VERSION: Final[int] = 1

CapabilityKind = Literal["read", "write"]
JsonScalarType = Literal["string", "integer", "number", "boolean"]


@dataclass(frozen=True)
class ToolParamSpec:
    """One parameter of an MCP tool."""

    name: str
    json_type: JsonScalarType
    description: str
    required: bool = False
    enum_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolCapability:
    """One Android MCP tool (`<namespace>_<action>`) and how it behaves."""

    key: str
    namespace: str
    kind: CapabilityKind
    works_locked: bool
    backend: str
    setup_hint: str
    description: str
    params: tuple[ToolParamSpec, ...] = ()


@dataclass(frozen=True)
class SpecialCapability:
    """A grant that is not an MCP tool (`shell`, `sms.otp`)."""

    key: str
    kind: CapabilityKind
    works_locked: bool
    description: str


@dataclass(frozen=True)
class EventFieldSpec:
    """One field of an event payload."""

    name: str
    field_type: JsonScalarType
    description: str


@dataclass(frozen=True)
class EventCapability:
    """One phone-side event, granted and subscribed as `events.<type>`."""

    event_type: str
    kind: Literal["read"]
    works_locked: bool
    description: str
    fields: tuple[EventFieldSpec, ...] = ()

    @property
    def key(self) -> str:
        """The grant key, `events.<type>`."""
        return f"{EVENT_GRANT_PREFIX}{self.event_type}"


EVENT_GRANT_PREFIX: Final[str] = "events."

Capability = ToolCapability | SpecialCapability | EventCapability


# (backend, setup_hint) per tool namespace. An empty setup_hint means the tools
# are always ready and need no user setup step.
_NAMESPACE_META: Final[dict[str, tuple[str, str]]] = {
    "screen": ("Accessibility (takeScreenshot)", "Turn on Accessibility for GAIA Bridge"),
    "input": ("Accessibility gestures", "Turn on Accessibility for GAIA Bridge"),
    "apps": ("PackageManager + Accessibility", "Turn on Accessibility for GAIA Bridge"),
    "intent": ("startActivity / broadcast", ""),
    "files": ("All-files access", "Grant all-files access to GAIA Bridge"),
    "net": ("DownloadManager", ""),
    "notif": ("NotificationListenerService", "Turn on notification access for GAIA Bridge"),
    "sms": ("SMS provider + SmsManager", "Grant SMS permission to GAIA Bridge"),
    "calls": ("CallLog + ACTION_CALL", "Grant phone permissions to GAIA Bridge"),
    "contacts": ("ContactsContract", "Grant contacts permission to GAIA Bridge"),
    "location": ("LocationManager", "Grant location permission to GAIA Bridge"),
    "clipboard": ("Accessibility (foreground only)", "Turn on Accessibility for GAIA Bridge"),
    "media": (
        "MediaSessionManager (via notification listener)",
        "Turn on notification access for GAIA Bridge",
    ),
    "settings": ("Shizuku settings", "Start Shizuku for GAIA Bridge"),
    "system": ("System services", ""),
}


def _tool(
    namespace: str,
    action: str,
    *,
    kind: CapabilityKind,
    works_locked: bool,
    description: str,
    params: tuple[ToolParamSpec, ...] = (),
) -> ToolCapability:
    """Build a tool capability, taking backend and setup hint from its namespace."""
    backend, setup_hint = _NAMESPACE_META[namespace]
    return ToolCapability(
        key=f"{namespace}_{action}",
        namespace=namespace,
        kind=kind,
        works_locked=works_locked,
        backend=backend,
        setup_hint=setup_hint,
        description=description,
        params=params,
    )


# --- The 38 MCP tools, in namespace/table order ---
_TOOLS: Final[tuple[ToolCapability, ...]] = (
    # screen
    _tool(
        "screen",
        "read_tree",
        kind="read",
        works_locked=False,
        description="Read the current UI hierarchy: nodes, text, bounds and accessibility ids.",
        params=(ToolParamSpec("max_depth", "integer", "Maximum node depth to return."),),
    ),
    _tool(
        "screen",
        "capture",
        kind="read",
        works_locked=False,
        description="Capture a screenshot of the current screen.",
    ),
    # input
    _tool(
        "input",
        "tap",
        kind="write",
        works_locked=False,
        description="Tap a screen coordinate.",
        params=(
            ToolParamSpec("x", "number", "Horizontal screen coordinate in pixels.", required=True),
            ToolParamSpec("y", "number", "Vertical screen coordinate in pixels.", required=True),
        ),
    ),
    _tool(
        "input",
        "swipe",
        kind="write",
        works_locked=False,
        description="Swipe from one screen coordinate to another.",
        params=(
            ToolParamSpec("x1", "number", "Start horizontal coordinate.", required=True),
            ToolParamSpec("y1", "number", "Start vertical coordinate.", required=True),
            ToolParamSpec("x2", "number", "End horizontal coordinate.", required=True),
            ToolParamSpec("y2", "number", "End vertical coordinate.", required=True),
            ToolParamSpec(
                "duration_ms", "integer", "Gesture duration in milliseconds (default 300)."
            ),
        ),
    ),
    _tool(
        "input",
        "type",
        kind="write",
        works_locked=False,
        description="Type text into the focused field.",
        params=(ToolParamSpec("text", "string", "Text to type.", required=True),),
    ),
    _tool(
        "input",
        "key",
        kind="write",
        works_locked=False,
        description="Press a system or navigation key.",
        params=(
            ToolParamSpec(
                "key",
                "string",
                "Key to press.",
                required=True,
                enum_values=(
                    "enter",
                    "back",
                    "home",
                    "recents",
                    "delete",
                    "tab",
                    "escape",
                ),
            ),
        ),
    ),
    # apps
    _tool(
        "apps",
        "list",
        kind="read",
        works_locked=True,
        description="List installed applications with their package names and labels.",
        params=(ToolParamSpec("include_system", "boolean", "Include preinstalled system apps."),),
    ),
    _tool(
        "apps",
        "launch",
        kind="write",
        works_locked=False,
        description="Launch an application by package name.",
        params=(ToolParamSpec("package", "string", "Package name to launch.", required=True),),
    ),
    _tool(
        "apps",
        "foreground",
        kind="read",
        works_locked=True,
        description="Report the package currently in the foreground.",
    ),
    # intent
    _tool(
        "intent",
        "send",
        kind="write",
        works_locked=False,
        description="Send an explicit intent or broadcast to another app.",
        params=(
            ToolParamSpec(
                "action", "string", "Intent action, e.g. android.intent.action.VIEW.", required=True
            ),
            ToolParamSpec("uri", "string", "Data URI for the intent."),
            ToolParamSpec("package", "string", "Target package to scope the intent to."),
        ),
    ),
    # files
    _tool(
        "files",
        "list",
        kind="read",
        works_locked=True,
        description="List entries in a directory.",
        params=(
            ToolParamSpec("path", "string", "Absolute directory path.", required=True),
            ToolParamSpec("recursive", "boolean", "Recurse into subdirectories."),
        ),
    ),
    _tool(
        "files",
        "read",
        kind="read",
        works_locked=True,
        description="Read a file's contents.",
        params=(
            ToolParamSpec("path", "string", "Absolute file path.", required=True),
            ToolParamSpec("max_bytes", "integer", "Maximum bytes to read."),
        ),
    ),
    _tool(
        "files",
        "write",
        kind="write",
        works_locked=True,
        description="Write or append to a file.",
        params=(
            ToolParamSpec("path", "string", "Absolute file path.", required=True),
            ToolParamSpec("content", "string", "Content to write.", required=True),
            ToolParamSpec("append", "boolean", "Append instead of overwriting."),
        ),
    ),
    _tool(
        "files",
        "move",
        kind="write",
        works_locked=True,
        description="Move or rename a file or directory.",
        params=(
            ToolParamSpec("source", "string", "Absolute source path.", required=True),
            ToolParamSpec("destination", "string", "Absolute destination path.", required=True),
        ),
    ),
    _tool(
        "files",
        "delete",
        kind="write",
        works_locked=True,
        description="Delete a file or directory.",
        params=(
            ToolParamSpec("path", "string", "Absolute path to delete.", required=True),
            ToolParamSpec("recursive", "boolean", "Delete directories recursively."),
        ),
    ),
    _tool(
        "files",
        "search",
        kind="read",
        works_locked=True,
        description="Search files by name or content under a directory.",
        params=(
            ToolParamSpec("query", "string", "Name or text to search for.", required=True),
            ToolParamSpec("path", "string", "Directory to search under (default storage root)."),
        ),
    ),
    # net
    _tool(
        "net",
        "download",
        kind="write",
        works_locked=True,
        description="Download a URL with the system DownloadManager.",
        params=(
            ToolParamSpec("url", "string", "URL to download.", required=True),
            ToolParamSpec("filename", "string", "Filename to save as."),
        ),
    ),
    # notif
    _tool(
        "notif",
        "list",
        kind="read",
        works_locked=True,
        description="List active notifications.",
        params=(ToolParamSpec("limit", "integer", "Maximum notifications to return."),),
    ),
    _tool(
        "notif",
        "reply",
        kind="write",
        works_locked=True,
        description="Reply to a notification through its RemoteInput action.",
        params=(
            ToolParamSpec("notification_id", "integer", "Notification id.", required=True),
            ToolParamSpec("text", "string", "Reply text.", required=True),
        ),
    ),
    _tool(
        "notif",
        "dismiss",
        kind="write",
        works_locked=True,
        description="Dismiss a notification.",
        params=(ToolParamSpec("notification_id", "integer", "Notification id.", required=True),),
    ),
    _tool(
        "notif",
        "action",
        kind="write",
        works_locked=True,
        description="Trigger one of a notification's actions.",
        params=(
            ToolParamSpec("notification_id", "integer", "Notification id.", required=True),
            ToolParamSpec("action_index", "integer", "Zero-based action index."),
        ),
    ),
    # sms
    _tool(
        "sms",
        "list",
        kind="read",
        works_locked=True,
        description="List SMS conversations, newest first.",
        params=(
            ToolParamSpec("limit", "integer", "Maximum conversations to return."),
            ToolParamSpec("address", "string", "Restrict to one phone number."),
        ),
    ),
    _tool(
        "sms",
        "read",
        kind="read",
        works_locked=True,
        description="Read messages in one SMS thread.",
        params=(
            ToolParamSpec("thread_id", "integer", "SMS thread id.", required=True),
            ToolParamSpec("limit", "integer", "Maximum messages to return."),
        ),
    ),
    _tool(
        "sms",
        "send",
        kind="write",
        works_locked=True,
        description="Send an SMS, optionally from a specific SIM on a dual-SIM phone.",
        params=(
            ToolParamSpec("address", "string", "Recipient phone number.", required=True),
            ToolParamSpec("text", "string", "Message text.", required=True),
            ToolParamSpec("subscription_id", "integer", "SIM subscription id to send from."),
        ),
    ),
    # calls
    _tool(
        "calls",
        "log",
        kind="read",
        works_locked=True,
        description="Read the call log, newest first.",
        params=(ToolParamSpec("limit", "integer", "Maximum entries to return."),),
    ),
    _tool(
        "calls",
        "place",
        kind="write",
        works_locked=False,
        description="Place a phone call.",
        params=(ToolParamSpec("number", "string", "Phone number to call.", required=True),),
    ),
    # contacts
    _tool(
        "contacts",
        "search",
        kind="read",
        works_locked=True,
        description="Search contacts by name, phone or email.",
        params=(
            ToolParamSpec("query", "string", "Text to search for.", required=True),
            ToolParamSpec("limit", "integer", "Maximum contacts to return."),
        ),
    ),
    _tool(
        "contacts",
        "read",
        kind="read",
        works_locked=True,
        description="Read one contact's full details.",
        params=(ToolParamSpec("contact_id", "string", "Contact id.", required=True),),
    ),
    # location
    _tool(
        "location",
        "current",
        kind="read",
        works_locked=True,
        description="Report the device's current location.",
        params=(ToolParamSpec("high_accuracy", "boolean", "Request a high-accuracy fix."),),
    ),
    # clipboard
    _tool(
        "clipboard",
        "read",
        kind="read",
        works_locked=False,
        description="Read the clipboard (requires GAIA to be in the foreground).",
    ),
    _tool(
        "clipboard",
        "write",
        kind="write",
        works_locked=False,
        description="Write text to the clipboard.",
        params=(ToolParamSpec("text", "string", "Text to place on the clipboard.", required=True),),
    ),
    # media
    _tool(
        "media",
        "sessions",
        kind="read",
        works_locked=True,
        description="List active media sessions.",
    ),
    _tool(
        "media",
        "control",
        kind="write",
        works_locked=True,
        description="Control a media session.",
        params=(
            ToolParamSpec(
                "action",
                "string",
                "Playback action.",
                required=True,
                enum_values=("play", "pause", "next", "previous", "stop"),
            ),
            ToolParamSpec("session_id", "string", "Media session id (default: active session)."),
        ),
    ),
    # settings
    _tool(
        "settings",
        "get",
        kind="read",
        works_locked=True,
        description="Read an Android settings value through Shizuku.",
        params=(
            ToolParamSpec(
                "namespace",
                "string",
                "Settings namespace.",
                required=True,
                enum_values=("system", "secure", "global"),
            ),
            ToolParamSpec("key", "string", "Settings key.", required=True),
        ),
    ),
    _tool(
        "settings",
        "put",
        kind="write",
        works_locked=True,
        description="Write an Android settings value through Shizuku.",
        params=(
            ToolParamSpec(
                "namespace",
                "string",
                "Settings namespace.",
                required=True,
                enum_values=("system", "secure", "global"),
            ),
            ToolParamSpec("key", "string", "Settings key.", required=True),
            ToolParamSpec("value", "string", "Value to write.", required=True),
        ),
    ),
    # system
    _tool(
        "system",
        "battery",
        kind="read",
        works_locked=True,
        description="Report battery level and charging state.",
    ),
    _tool(
        "system",
        "connectivity",
        kind="read",
        works_locked=True,
        description="Report network connectivity and transport.",
    ),
    _tool(
        "system",
        "volume",
        kind="write",
        works_locked=True,
        description="Read or set a volume stream's level.",
        params=(
            ToolParamSpec(
                "stream",
                "string",
                "Audio stream.",
                enum_values=("music", "ring", "alarm", "notification", "call"),
            ),
            ToolParamSpec("level", "integer", "Level to set; omit to read."),
        ),
    ),
)


# --- The two non-tool grants ---
_SPECIAL: Final[tuple[SpecialCapability, ...]] = (
    SpecialCapability(
        key="shell",
        kind="write",
        works_locked=True,
        description="Run shell commands on the phone (run_on_device over exec.* frames).",
    ),
    SpecialCapability(
        key="sms.otp",
        kind="read",
        works_locked=True,
        description="Show SMS one-time codes instead of redacting them to [OTP hidden].",
    ),
)


# --- The 12 event types ---
_EVENTS: Final[tuple[EventCapability, ...]] = (
    EventCapability(
        event_type="notification.posted",
        kind="read",
        works_locked=True,
        description="A notification was posted.",
        fields=(
            EventFieldSpec("package", "string", "Posting app's package name."),
            EventFieldSpec("app_name", "string", "Posting app's display name."),
            EventFieldSpec("title", "string", "Notification title."),
            EventFieldSpec("text", "string", "Notification body text."),
            EventFieldSpec("key", "string", "Notification key."),
        ),
    ),
    EventCapability(
        event_type="notification.removed",
        kind="read",
        works_locked=True,
        description="A notification was removed.",
        fields=(
            EventFieldSpec("package", "string", "App's package name."),
            EventFieldSpec("key", "string", "Notification key."),
            EventFieldSpec("reason", "string", "Why the notification was removed."),
        ),
    ),
    EventCapability(
        event_type="sms.received",
        kind="read",
        works_locked=True,
        description="An SMS was received.",
        fields=(
            EventFieldSpec("sender", "string", "Sender's phone number."),
            EventFieldSpec("body", "string", "Message body."),
            EventFieldSpec("sim_slot", "integer", "SIM slot the message arrived on."),
            EventFieldSpec("subscription_id", "integer", "SIM subscription id."),
        ),
    ),
    EventCapability(
        event_type="call.incoming",
        kind="read",
        works_locked=True,
        description="An incoming call is ringing.",
        fields=(
            EventFieldSpec("phone_number", "string", "Caller's number."),
            EventFieldSpec("call_state", "string", "Call state, e.g. ringing."),
            EventFieldSpec("subscription_id", "integer", "SIM subscription id."),
        ),
    ),
    EventCapability(
        event_type="call.ended",
        kind="read",
        works_locked=True,
        description="A call ended.",
        fields=(
            EventFieldSpec("phone_number", "string", "The other party's number."),
            EventFieldSpec("call_state", "string", "Final call state, e.g. ended or missed."),
            EventFieldSpec("duration_seconds", "integer", "Call duration in seconds."),
        ),
    ),
    EventCapability(
        event_type="app.foreground",
        kind="read",
        works_locked=True,
        description="A different app came to the foreground.",
        fields=(
            EventFieldSpec("package", "string", "Foreground app's package name."),
            EventFieldSpec("app_name", "string", "Foreground app's display name."),
        ),
    ),
    EventCapability(
        event_type="screen.on",
        kind="read",
        works_locked=True,
        description="The screen turned on.",
        fields=(EventFieldSpec("reason", "string", "Why the screen turned on."),),
    ),
    EventCapability(
        event_type="screen.off",
        kind="read",
        works_locked=True,
        description="The screen turned off.",
    ),
    EventCapability(
        event_type="device.unlocked",
        kind="read",
        works_locked=True,
        description="The device was unlocked.",
    ),
    EventCapability(
        event_type="download.completed",
        kind="read",
        works_locked=True,
        description="A DownloadManager download finished.",
        fields=(
            EventFieldSpec("download_id", "integer", "DownloadManager download id."),
            EventFieldSpec("filename", "string", "Saved file name."),
            EventFieldSpec("url", "string", "Source URL."),
            EventFieldSpec("status", "string", "Final download status."),
            EventFieldSpec("reason", "string", "Failure reason, when not successful."),
        ),
    ),
    EventCapability(
        event_type="battery.low",
        kind="read",
        works_locked=True,
        description="Battery dropped to a low level.",
        fields=(
            EventFieldSpec("level", "integer", "Battery percentage."),
            EventFieldSpec("is_charging", "boolean", "Whether the device is charging."),
        ),
    ),
    EventCapability(
        event_type="connectivity.changed",
        kind="read",
        works_locked=True,
        description="The device's network connectivity changed.",
        fields=(
            EventFieldSpec("connected", "boolean", "Whether the device has connectivity."),
            EventFieldSpec("transport", "string", "Active transport, e.g. wifi or cellular."),
            EventFieldSpec("reason", "string", "What changed."),
        ),
    ),
)


TOOL_CAPABILITIES: Final[dict[str, ToolCapability]] = {tool.key: tool for tool in _TOOLS}
SPECIAL_CAPABILITIES: Final[dict[str, SpecialCapability]] = {cap.key: cap for cap in _SPECIAL}
EVENT_CAPABILITIES: Final[dict[str, EventCapability]] = {event.key: event for event in _EVENTS}
ALL_CAPABILITIES: Final[dict[str, Capability]] = {
    **TOOL_CAPABILITIES,
    **SPECIAL_CAPABILITIES,
    **EVENT_CAPABILITIES,
}
ANDROID_TOOL_NAMES: Final[tuple[str, ...]] = tuple(TOOL_CAPABILITIES)
ANDROID_EVENT_TYPES: Final[tuple[str, ...]] = tuple(event.event_type for event in _EVENTS)


def get_capability(key: str) -> Capability | None:
    """Return the capability a grant key names, or None when it is not in the catalog."""
    return ALL_CAPABILITIES.get(key)


def is_known_capability(key: str) -> bool:
    """Whether a grant key names a capability in the catalog."""
    return key in ALL_CAPABILITIES


def is_android_tool_capability(key: str) -> bool:
    """Whether a grant key names an Android MCP tool."""
    return key in TOOL_CAPABILITIES


def event_type_from_grant(key: str) -> str | None:
    """Return the event type an `events.<type>` grant names, or None if it names none."""
    event = EVENT_CAPABILITIES.get(key)
    return event.event_type if event is not None else None


def grant_key_for_event(event_type: str) -> str:
    """Return the grant key for an event type (`<type>` -> `events.<type>`)."""
    return f"{EVENT_GRANT_PREFIX}{event_type}"


# --- Generated-JSON payload ---


class ToolParamPayload(TypedDict):
    """One tool parameter in the generated JSON."""

    name: str
    jsonType: JsonScalarType
    description: str
    required: bool
    enumValues: list[str]


class ToolPayload(TypedDict):
    """One tool capability in the generated JSON."""

    name: str
    namespace: str
    kind: CapabilityKind
    worksLocked: bool
    backend: str
    setupHint: str
    description: str
    params: list[ToolParamPayload]


class SpecialPayload(TypedDict):
    """One non-tool grant in the generated JSON."""

    name: str
    kind: CapabilityKind
    worksLocked: bool
    description: str


class EventFieldPayload(TypedDict):
    """One event payload field in the generated JSON."""

    name: str
    fieldType: JsonScalarType
    description: str


class EventPayload(TypedDict):
    """One event capability in the generated JSON."""

    key: str
    eventType: str
    kind: Literal["read"]
    worksLocked: bool
    description: str
    fields: list[EventFieldPayload]


class CapabilitiesPayload(TypedDict):
    """The full capability catalog exported for the Android app."""

    version: int
    serverKey: str
    tools: list[ToolPayload]
    special: list[SpecialPayload]
    events: list[EventPayload]


def dump_capabilities_payload() -> CapabilitiesPayload:
    """Build the JSON-serializable capability catalog the Android app reads."""
    return {
        "version": CATALOG_VERSION,
        "serverKey": SERVER_KEY,
        "tools": [
            {
                "name": tool.key,
                "namespace": tool.namespace,
                "kind": tool.kind,
                "worksLocked": tool.works_locked,
                "backend": tool.backend,
                "setupHint": tool.setup_hint,
                "description": tool.description,
                "params": [
                    {
                        "name": param.name,
                        "jsonType": param.json_type,
                        "description": param.description,
                        "required": param.required,
                        "enumValues": list(param.enum_values),
                    }
                    for param in tool.params
                ],
            }
            for tool in TOOL_CAPABILITIES.values()
        ],
        "special": [
            {
                "name": cap.key,
                "kind": cap.kind,
                "worksLocked": cap.works_locked,
                "description": cap.description,
            }
            for cap in SPECIAL_CAPABILITIES.values()
        ],
        "events": [
            {
                "key": event.key,
                "eventType": event.event_type,
                "kind": event.kind,
                "worksLocked": event.works_locked,
                "description": event.description,
                "fields": [
                    {
                        "name": field.name,
                        "fieldType": field.field_type,
                        "description": field.description,
                    }
                    for field in event.fields
                ],
            }
            for event in EVENT_CAPABILITIES.values()
        ],
    }
