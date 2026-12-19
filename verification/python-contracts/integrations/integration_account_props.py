"""A user's accounts on one integration: its status and its primary.

Rules: (1) an integration reads connected while any account works and expired only once every
account died (services/integrations/integration_accounts.py:16); (2) the primary stays primary
while it exists, and when it is gone the oldest live account (else the oldest) takes over (:23).
Why: one dead secondary Gmail must not show the whole integration disconnected, and workflows must
not silently switch mailbox.
"""

from datetime import UTC, datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.constants.integrations import IntegrationStatus
from app.models.integration_models import IntegrationAccount
from app.services.integrations.integration_accounts import derive_status, pick_primary

DIED = datetime(2026, 1, 1, tzinfo=UTC)


def _accounts(live: list[bool]) -> list[IntegrationAccount]:
    return [
        IntegrationAccount(
            id=f"a{n}",
            connected_account_id=f"c{n}",
            label=f"l{n}",
            expired_at=None if works else DIED,
        )
        for n, works in enumerate(live)
    ]


def status_follows_the_accounts(live: list[bool]) -> None:
    """Check connected iff one account works, expired iff all died, created iff none exist."""
    assert len(live) <= 4
    status = derive_status(_accounts(live))
    if any(live):
        assert status == IntegrationStatus.CONNECTED
    elif live:
        assert status == IntegrationStatus.EXPIRED
    else:
        assert status == IntegrationStatus.CREATED


def the_primary_is_stable(live: list[bool], current: int) -> None:
    """Check the current primary is kept while it exists, else the oldest live (then oldest) account."""
    assert len(live) <= 4
    assert -1 <= current <= 4
    accounts = _accounts(live)
    chosen = pick_primary(accounts, f"a{current}")
    if current < len(live) and current >= 0:
        assert chosen == f"a{current}"
    elif any(live):
        assert chosen == f"a{live.index(True)}"
    elif live:
        assert chosen == "a0"
    else:
        assert chosen is None
