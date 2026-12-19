"""The grant lifecycle of connected apps: how a grant ends."""

from datetime import UTC, datetime

from app.constants.connected_apps import CONNECTED_APP_GRANT_IDLE_EXPIRY
from app.db.repositories.connected_app_grants import connected_app_grant_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.connected_app_models import ConnectedAppGrantDocument, ConnectedAppRevokeReason
from app.services.analytics_service import capture
from shared.py.analytics import UserId
from shared.py.analytics.catalog.connected_apps import ConnectedAppRevoked
from shared.py.wide_events import log


def _report_after_commit(revoked: list[ConnectedAppGrantDocument]) -> None:
    async def report() -> None:
        for grant in revoked:
            reason = grant.revoke_reason
            log.audit(
                "connected app grant revoked", actor=grant.user_id, resource=grant.id, reason=reason
            )
            if reason is not None:
                capture(UserId(grant.user_id), ConnectedAppRevoked(reason=reason.value))

    current_unit().after_commit(report)


@unit_of_work
async def revoke_all_for_removed_member(user_id: str) -> int:
    """Disconnect every app of a member removed from a self-host instance; returns how many.

    A grant already idle past CONNECTED_APP_GRANT_IDLE_EXPIRY is left to expire as idle.
    """
    now = datetime.now(UTC)
    revoked = await connected_app_grant_repository.revoke_seen_since(
        user_id,
        seen_since=now - CONNECTED_APP_GRANT_IDLE_EXPIRY,
        reason=ConnectedAppRevokeReason.MEMBER_REMOVED,
        at=now,
    )
    _report_after_commit(revoked)
    return len(revoked)
