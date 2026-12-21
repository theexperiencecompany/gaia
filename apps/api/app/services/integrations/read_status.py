"""Whether GAIA can read each of a user's integrations, and why not: one owner for every surface.

A dead sign-in is the record's EXPIRED status, written where sign-ins die; every other reason is
its read_issue, written here by the connect and by each brief's read of the app.
"""

from app.constants.integrations import ReadIssue
from app.db.repositories.user_integrations import user_integration_repository
from app.services.integrations.user_integration_status import announce_integration_changed
from app.services.integrations.user_integrations import invalidate_user_integration_caches
from shared.py.wide_events import log


async def record_read(
    user_id: str,
    integration_id: str,
    issue: ReadIssue | None,
    *,
    only_from: ReadIssue | None = None,
) -> None:
    """Record how GAIA's latest read of the integration went, None when it read; tell open pages on a change."""
    if await user_integration_repository.set_read_issue(
        user_id, integration_id, issue, only_from=only_from
    ):
        log.info("integrations.read_issue_changed", integration_id=integration_id, read_issue=issue)
        await _changed(user_id, integration_id)


async def record_first_read(user_id: str, integration_id: str) -> bool:
    """Stamp GAIA's first read of the integration; True when this read is it."""
    return await user_integration_repository.mark_first_read(user_id, integration_id)


async def _changed(user_id: str, integration_id: str) -> None:
    """Tell every surface caching the record, and open pages, that its read status moved."""
    await invalidate_user_integration_caches(user_id)
    await announce_integration_changed(user_id, integration_id)
