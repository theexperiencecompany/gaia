"""What the sandbox's CDP connection may send: an allowlist, one rule per method.

The model's own Python drives the browser from the user's sandbox, so every command it
sends is untrusted. A command is forwarded, gated (proxy_gate.py decides from the page),
or refused. Anything not named here is refused, so a new CDP method is denied until it
is reviewed into this table.
"""

from __future__ import annotations

from enum import StrEnum

from app.browser_host.sandbox_wire import (
    ATTACH_FILE_METHOD,
    BATCH_METHOD,
    CALL_FUNCTION_METHOD,
    DIALOG_METHOD,
    DOWNLOAD_PART_METHOD,
    DOWNLOADS_METHOD,
    EVALUATE_METHOD,
    FILE_PART_METHOD,
    FOCUS_METHOD,
    INSERT_TEXT_METHOD,
    KEY_METHOD,
    MOUSE_METHOD,
    SENDS_METHOD,
)


class CdpRule(StrEnum):
    """How the proxy treats one command from the sandbox."""

    #: Reads and harmless state: forwarded as is.
    FORWARD = "forward"
    #: Opens a URL: forwarded after the scheme and public-host checks.
    NAVIGATE = "navigate"
    #: Runs page JavaScript: side-effect free unless a pinned helper or a permit.
    EVALUATE = "evaluate"
    #: A mouse event: a press is hit-tested against the final-step and user-only rules.
    POINTER = "pointer"
    #: A key event: Enter and Space are checked like a click, typing like insertText.
    KEY = "key"
    #: Text typed into the focused element: refused into a sign-in or code field.
    TYPE = "type"
    #: Reloads the page: sent as a fresh load of its address, so a form's result never re-posts.
    RELOAD = "reload"
    #: Answers a JavaScript dialog: accepting a confirm or prompt is a final step.
    DIALOG = "dialog"
    #: GAIA's own batch: its commands run here, in order, each under this table.
    BATCH = "batch"
    #: A file GAIA attaches: its parts are kept on the host, and which field it goes in is the user's to allow.
    FILE = "file"
    #: The session's downloads, answered from the host's own directory.
    DOWNLOADS = "downloads"
    #: Waits for what the last press sends, and holds it for GAIA to judge.
    SENDS = "sends"
    #: Never reaches the engine.
    REFUSE = "refuse"


RELOAD_METHOD = "Page.reload"
NAVIGATE_METHOD = "Page.navigate"

_FORWARDED = frozenset(
    {
        "Accessibility.enable",
        "Accessibility.disable",
        "Accessibility.getFullAXTree",
        "Accessibility.getPartialAXTree",
        "Accessibility.queryAXTree",
        "Accessibility.getChildAXNodes",
        "Browser.getVersion",
        "BrowserUse.getCaptchaSolverEnabled",
        "DOM.enable",
        "DOM.disable",
        "DOM.getDocument",
        "DOM.describeNode",
        "DOM.querySelector",
        "DOM.querySelectorAll",
        "DOM.resolveNode",
        "DOM.requestNode",
        "DOM.getBoxModel",
        "DOM.getContentQuads",
        "DOM.getNodeForLocation",
        "DOM.getOuterHTML",
        "DOM.getFrameOwner",
        FOCUS_METHOD,
        "DOM.scrollIntoViewIfNeeded",
        "Emulation.setEmulatedMedia",
        "Input.synthesizeScrollGesture",
        "Log.enable",
        "Network.enable",
        "Network.disable",
        "Page.enable",
        "Page.disable",
        "Page.getFrameTree",
        "Page.getLayoutMetrics",
        "Page.getNavigationHistory",
        "Page.captureScreenshot",
        "Page.bringToFront",
        "Page.stopLoading",
        "Page.setLifecycleEventsEnabled",
        "Runtime.enable",
        "Runtime.disable",
        "Runtime.getProperties",
        "Runtime.releaseObject",
        "Runtime.releaseObjectGroup",
        "Runtime.runIfWaitingForDebugger",
        "Target.getTargets",
        "Target.getTargetInfo",
        "Target.attachToTarget",
        "Target.detachFromTarget",
        "Target.activateTarget",
        "Target.closeTarget",
        "Target.setAutoAttach",
        "Target.setDiscoverTargets",
    }
)
#: The commands a Gaia.batch may carry: input, focus and page reads, never navigation or another batch.
BATCHABLE = frozenset(
    {
        MOUSE_METHOD,
        KEY_METHOD,
        INSERT_TEXT_METHOD,
        FOCUS_METHOD,
        "DOM.scrollIntoViewIfNeeded",
        "DOM.getBoxModel",
        EVALUATE_METHOD,
        CALL_FUNCTION_METHOD,
    }
)
_NAVIGATIONS = frozenset(
    {
        "Page.navigate",
        "Page.navigateToHistoryEntry",
        "Target.createTarget",
    }
)
_RULES: dict[str, CdpRule] = {
    **dict.fromkeys(_FORWARDED, CdpRule.FORWARD),
    **dict.fromkeys(_NAVIGATIONS, CdpRule.NAVIGATE),
    RELOAD_METHOD: CdpRule.RELOAD,
    EVALUATE_METHOD: CdpRule.EVALUATE,
    CALL_FUNCTION_METHOD: CdpRule.EVALUATE,
    MOUSE_METHOD: CdpRule.POINTER,
    KEY_METHOD: CdpRule.KEY,
    INSERT_TEXT_METHOD: CdpRule.TYPE,
    DIALOG_METHOD: CdpRule.DIALOG,
    BATCH_METHOD: CdpRule.BATCH,
    FILE_PART_METHOD: CdpRule.FILE,
    ATTACH_FILE_METHOD: CdpRule.FILE,
    DOWNLOADS_METHOD: CdpRule.DOWNLOADS,
    DOWNLOAD_PART_METHOD: CdpRule.DOWNLOADS,
    SENDS_METHOD: CdpRule.SENDS,
}

#: A download starting and moving on: Chrome sends every session's to every connection.
DOWNLOAD_BEGINS = "Browser.downloadWillBegin"
DOWNLOAD_PROGRESS = "Browser.downloadProgress"
#: Engine events the sandbox never sees: raw headers carrying the context's cookies, HttpOnly ones
#: included, which page JavaScript itself cannot read, and the names of other users' downloads.
WITHHELD_EVENTS = frozenset(
    {
        DOWNLOAD_BEGINS,
        DOWNLOAD_PROGRESS,
        "Fetch.requestPaused",
        "Network.requestWillBeSentExtraInfo",
        "Network.responseReceivedExtraInfo",
    }
)
#: A JavaScript dialog (alert, confirm, prompt, leave page) opening on a page, and closing.
DIALOG_OPENING = "Page.javascriptDialogOpening"
DIALOG_CLOSED = "Page.javascriptDialogClosed"
#: A request's body: a sign-in posts the typed password there, in encodings no mask can list.
REQUEST_WILL_BE_SENT = "Network.requestWillBeSent"
WITHHELD_REQUEST_FIELDS = ("postData", "postDataEntries")


def rule_for(method: object) -> CdpRule:
    """Return how the proxy treats a sandbox command; anything unnamed is refused."""
    return _RULES.get(method, CdpRule.REFUSE) if isinstance(method, str) else CdpRule.REFUSE
