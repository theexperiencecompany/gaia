"""Browser automation events."""

from typing import ClassVar

from shared.py.analytics.catalog.base import ServerEvent
from shared.py.analytics.catalog.properties import Identifier

__all__ = [
    "BrowserHandoffResolved",
    "BrowserImportTokenMinted",
    "BrowserLoginsImported",
    "BrowserReopenRequested",
    "BrowserTaskFinished",
]


class BrowserTaskFinished(ServerEvent):
    """A live browser was released, however it ended; captured once, by the one release path, never on open."""

    event: ClassVar[str] = "browser:task_finished"
    budget_per_user_day: ClassVar[int] = 50

    #: How its task stands: completed, failed, cancelled, or paused to reopen when the user answers.
    outcome: Identifier
    #: Why it was released: closed, run_failed, stopped, idle, host_gone, paused, capped,
    #: unreachable or out_of_time.
    reason: Identifier
    #: Step cards the browser showed: one per browser_python cell and per page-open attempt
    #: since browser-use 1.0 (2026-12); one per browser_act step before it, so compare within one side.
    steps: int
    #: From browser_open to its release.
    duration_ms: int
    #: The conversation's surface category; None when the run names none.
    source: Identifier | None = None


class BrowserHandoffResolved(ServerEvent):
    """A human resolved a browser handoff: continued it or cancelled the run."""

    event: ClassVar[str] = "browser:handoff_resolved"
    budget_per_user_day: ClassVar[int] = 50

    decision: Identifier
    with_note: bool
    #: The user signed in to the real site in the phone app, which handed GAIA the login.
    signed_in_on_phone: bool = False


class BrowserReopenRequested(ServerEvent):
    """The user asked, on a live link that lapsed first, for the browser back."""

    event: ClassVar[str] = "browser:reopen_requested"
    budget_per_user_day: ClassVar[int] = 50


class BrowserImportTokenMinted(ServerEvent):
    """The web session minted a gaia connect import code; first half of the login import funnel."""

    event: ClassVar[str] = "browser:import_token_minted"
    budget_per_user_day: ClassVar[int] = 50


class BrowserLoginsImported(ServerEvent):
    """The gaia connect CLI redeemed its code and uploaded browser logins; second half of the funnel."""

    event: ClassVar[str] = "browser:logins_imported"
    budget_per_user_day: ClassVar[int] = 50

    host_count: int
    cookie_count: int
    source_browser: Identifier | None = None
