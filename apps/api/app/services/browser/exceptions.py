"""Typed failures for the browser-automation capability."""

from app.browser_host.wire import ConflictReason
from app.constants.browser import BROWSER_RECORD_STALE
from app.services.hil.errors import NothingDoneError


class BrowserAutomationError(Exception):
    """Base class for all browser-automation failures."""


class BrowserUnavailableError(BrowserAutomationError):
    """The capability cannot run: disabled, missing config, or the browser host unreachable."""


class BrowserSessionGone(BrowserUnavailableError):
    """The browser host no longer holds the session: its engine died or the host restarted."""


class BrowserRecordStale(BrowserUnavailableError):
    """The live browser's record moved on, or was closed, since this process read it."""

    def __init__(self, conversation_id: str) -> None:
        super().__init__(BROWSER_RECORD_STALE)
        self.conversation_id = conversation_id


class BrowserNotOpen(BrowserAutomationError):
    """A browser tool ran in a conversation with no browser open: browser_open comes first."""


class StepNotTaken(BrowserAutomationError, NothingDoneError):
    """A step the user approved was not taken: the page no longer offers it as it was."""


class BrowserWaitsOnUser(BrowserAutomationError):
    """An unattended run would reach a site where a step only the user can take still waits on them."""


class BrowserConcurrencyLimit(BrowserAutomationError):
    """Too many browser sessions are already running for this deployment."""


class BrowserHostFull(BrowserConcurrencyLimit):
    """The browser host has no room, however few browsers this user holds."""


class BrowserHandoffNotOwned(BrowserAutomationError):
    """The caller does not own the browser handoff it tried to resolve."""


class BrowserHostConflict(BrowserAutomationError):
    """The host refused a step as asked: a secret's field is off its site or shows it, or a refusal cannot be permitted."""

    def __init__(self, reason: ConflictReason) -> None:
        super().__init__(reason.value)
        self.reason = reason
