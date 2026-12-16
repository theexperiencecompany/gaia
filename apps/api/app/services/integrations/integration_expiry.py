"""The one transition that marks a user's connected account dead.

Two callers, same state change, different escalation: the Composio
connection-lifecycle webhook runs it and then announces it (the user is not
looking at GAIA, so the notification and the live page update are the whole
point), and the tool-execution reconciliation path runs it silently (the user is
mid-conversation and is handed a connect card in the same turn).

The integration itself only reads as expired once every account has died.
Pausing workflows is the *caller's* job, decided off the returned outcome: the
transition is reachable from the Composio tool wrapper, so importing the
workflow layer here would close an import cycle (workflow.service ->
trigger_service/generation_service -> composio_service -> back to this module).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import IntegrationStatus
from app.constants.log_tags import LogTag
from app.constants.notifications import LinkPurpose, NotificationChannel, NotificationKind
from app.models.integration_models import IntegrationAccount
from app.models.notification.details_models import IntegrationExpiredNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.tell_models import AccountSignedOut, ExpiryCause, Tell, TellLink
from app.services.conversation.tell_queue import tell_user
from app.services.integrations.integration_accounts import (
    get_account_record,
    primary_account,
    save_accounts,
)
from app.services.integrations.user_integration_status import announce_integration_changed
from app.services.integrations_fs import schedule_user_integrations_sync
from app.utils.integration_links import integration_connect_path
from shared.py.wide_events import log

# Which detection path drove this transition — carried into the wide event so a
# proactive expiry is distinguishable from one reconciled off a failed tool call.
ExpiryTrigger = Literal["webhook", "tool_execution"]


@dataclass(frozen=True)
class AccountExpired:
    account: IntegrationAccount
    account_count: int
    was_primary: bool
    # Every account is now dead, so the integration itself reads expired.
    integration_expired: bool

    @property
    def stops_workflows(self) -> bool:
        """Workflow triggers live on the primary, so its death halts them even with others alive."""
        return self.integration_expired or self.was_primary


async def expire_account(
    user_id: str,
    integration_id: str,
    connected_account_id: str | None,
    *,
    trigger: ExpiryTrigger,
    reason: str | None = None,
) -> AccountExpired | None:
    """Mark one account dead (None names the primary); None when nothing changed.

    No-ops: no record (never fabricates one), an account GAIA does not track (a
    superseded or legacy one), or one already expired (idempotent, so a flapping
    account cannot notify twice without a real reconnect in between).
    """
    log.set_ns(
        "integration_expiry",
        user_id=user_id,
        integration_id=integration_id,
        reason=reason,
        trigger=trigger,
        connected_account_id=connected_account_id,
    )
    record = await get_account_record(user_id, integration_id)
    if record is None:
        log.set_ns("integration_expiry", outcome="no_record")
        return None
    account = (
        record.find_provider_account(connected_account_id)
        if connected_account_id
        else primary_account(record)
    )
    if account is None:
        log.set_ns("integration_expiry", outcome="untracked_account")
        return None
    if account.status == IntegrationStatus.EXPIRED:
        log.set_ns("integration_expiry", outcome="already_expired")
        return None

    dead = account.model_copy(
        update={
            "expired_at": datetime.now(UTC),
            "expired_reason": reason,
        }
    )
    accounts = [dead if a is account else a for a in record.accounts]
    saved = await save_accounts(
        user_id, integration_id, accounts, record.primary_account_id, expired_reason=reason
    )
    schedule_user_integrations_sync(user_id)

    outcome = AccountExpired(
        account=dead,
        account_count=len(accounts),
        was_primary=record.primary_account_id == account.id,
        integration_expired=saved.status == IntegrationStatus.EXPIRED,
    )
    log.set_ns(
        "integration_expiry",
        outcome="expired",
        was_primary=outcome.was_primary,
        integration_expired=outcome.integration_expired,
    )
    log.warning(
        f"{LogTag.INTEGRATION} Connected account expired",
        user_id=user_id,
        integration_id=integration_id,
        reason=reason,
        trigger=trigger,
        integration_expired=outcome.integration_expired,
    )
    return outcome


# Composio types `status_reason` as a bare `Optional[str]` (SDK's webhook
# payload and REST response); `refresh_token_revoked` is the only value
# observed, so this matches known tokens rather than a guessed enum.
_EXPIRY_CAUSE_BY_TOKEN: tuple[tuple[str, ExpiryCause], ...] = (
    ("revoked", ExpiryCause.REVOKED),
    ("expired", ExpiryCause.EXPIRED),
)


def _expiry_cause(reason: str | None) -> ExpiryCause | None:
    """Read why the connection died, or None when the reason is unrecognised.

    Only a single machine token is ever interpreted: the tool-execution path passes
    a raw Composio error sentence as the reason, and developer text must never reach
    what GAIA tells the user.
    """
    if not reason:
        return None
    token = reason.strip().lower()
    if len(token.split()) != 1:
        return None
    return next((cause for marker, cause in _EXPIRY_CAUSE_BY_TOKEN if marker in token), None)


async def announce_account_expiry(
    user_id: str,
    integration_id: str,
    expired: AccountExpired,
    paused_workflows: Sequence[str],
    reason: str | None,
) -> None:
    """Flip an open integrations page live, then leave a persistent Reconnect nudge."""
    integration = get_integration_by_id(integration_id)
    integration_name = integration.name if integration else integration_id
    await announce_integration_changed(user_id, integration_id)

    await tell_user(
        Tell(
            # One per account lost: reconnecting gives the account a new id, so a later loss is new.
            id=notification_id(user_id, "integration_expired", integration_id, expired.account.id),
            user_id=user_id,
            facts=(
                AccountSignedOut(
                    integration=integration_name,
                    account=expired.account.display_name if expired.account_count > 1 else None,
                    cause=_expiry_cause(reason),
                    paused_workflows=tuple(paused_workflows),
                ),
            ),
            links=(
                TellLink(
                    purpose=LinkPurpose.RECONNECT,
                    url=integration_connect_path(integration_id, expired.account.id),
                    name=integration_name,
                ),
            ),
            source=NotificationSourceEnum.INTEGRATION_EXPIRED,
            type=NotificationType.WARNING,
            channels=(ChannelConfig(channel_type=NotificationChannel.INAPP),),
            details=IntegrationExpiredNotification(
                kind=NotificationKind.INTEGRATION_EXPIRED,
                integration_id=integration_id,
                paused_workflows=len(paused_workflows),
            ),
        )
    )
