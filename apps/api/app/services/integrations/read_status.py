"""Whether GAIA can read each of a user's integrations, and why not: one owner for every surface.

A dead sign-in is the record's EXPIRED status, written where sign-ins die; every other reason is
its read_issue, written by the connect and by each brief's read of the app. The brief and the
integrations page both read it from here.
"""

from typing import NamedTuple

from app.config.oauth_config import canonical_integration_id
from app.constants.integrations import IntegrationStatus, ReadIssue, ReadReason
from app.db.repositories.user_integrations import user_integration_repository
from app.db.unit_of_work import unit_of_work
from app.models.integration_models import UserIntegrationDocument
from app.services.integrations.user_integration_status import announce_integration_changed
from app.services.integrations.user_integrations import (
    integration_names,
    invalidate_user_integration_caches,
)
from shared.py.wide_events import log


class UnreadIntegration(NamedTuple):
    """An integration GAIA cannot read now, by its display name, and why."""

    integration_id: str
    name: str
    reason: ReadReason


def read_reason(record: UserIntegrationDocument) -> ReadReason | None:
    """Return why GAIA cannot read the integration; None when it can, or was never signed in."""
    if record.status == IntegrationStatus.EXPIRED:
        return ReadReason.SIGNED_OUT
    if record.status != IntegrationStatus.CONNECTED or record.read_issue is None:
        return None
    return ReadReason(record.read_issue.value)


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


async def record_read_ok(user_id: str, integration_id: str) -> bool:
    """Record that GAIA read the integration; True when it was its first read ever."""
    cleared, first = await _clear_and_stamp(user_id, integration_id)
    if cleared:
        log.info("integrations.read_issue_changed", integration_id=integration_id, read_issue=None)
        await _changed(user_id, integration_id)
    return first


@unit_of_work
async def _clear_and_stamp(user_id: str, integration_id: str) -> tuple[bool, bool]:
    """Clear the read issue and stamp the first read together; say whether each changed."""
    cleared = await user_integration_repository.set_read_issue(user_id, integration_id, None)
    first = await user_integration_repository.mark_first_read(user_id, integration_id)
    return cleared, first


async def _changed(user_id: str, integration_id: str) -> None:
    """Tell every surface caching the record, and open pages, that its read status moved."""
    await invalidate_user_integration_caches(user_id)
    await announce_integration_changed(user_id, integration_id)


async def unread_integrations(user_id: str) -> list[UnreadIntegration]:
    """Return every integration GAIA cannot read now, in id order, by the status each record stores."""
    reasons = {
        canonical_integration_id(record.integration_id): reason
        for record in await user_integration_repository.list_for_user(user_id)
        if (reason := read_reason(record)) is not None
    }
    names = await integration_names(set(reasons))
    return [UnreadIntegration(iid, name, reasons[iid]) for iid, name in names.items()]
