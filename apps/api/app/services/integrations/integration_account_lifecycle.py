"""Connecting, removing and re-ranking a user's accounts on one Composio integration.

The primary is the account workflow triggers are registered against, so any
change of primary re-registers them.
"""

from dataclasses import dataclass

from app.agents.tools.execute.effect_claims import purge_doc_create_claims
from app.config.oauth_config import get_integration_by_id
from app.constants.integrations import (
    MAX_ACCOUNTS_PER_INTEGRATION,
    AccountConnectOutcome,
    IntegrationStatus,
)
from app.constants.log_tags import LogTag
from app.models.integration_models import (
    IntegrationAccount,
    UserIntegrationDocument,
    new_account_id,
)
from app.models.oauth_models import OAuthIntegration
from app.services.analytics_service import capture
from app.services.composio.composio_service import get_composio_service
from app.services.integrations.account_identity import account_label, fetch_account_identity
from app.services.integrations.integration_accounts import (
    append_account_if_absent,
    get_account_record,
    pick_primary,
    save_accounts,
    set_account_nickname,
    transition_account,
)
from app.services.integrations.integration_connection_service import disconnect_integration
from app.services.triggers.subscription_service import (
    AccountScope,
    resync_subscriptions_for_trigger_names,
)
from app.services.workflow.trigger_service import TriggerService
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import (
    IntegrationAccountAdded,
    IntegrationAccountRemoved,
    IntegrationAccountRenamed,
    IntegrationPrimaryChanged,
)
from shared.py.wide_events import log


@dataclass(frozen=True)
class AccountConnected:
    account: IntegrationAccount
    primary_changed: bool
    outcome: AccountConnectOutcome
    # The primary signed back in (in place, or as a new provider account for the same
    # identity), so what is bound to its provider account must be bound again.
    primary_restored: bool = False


@dataclass(frozen=True)
class AccountLimitReached:
    limit: int


async def _identity_or_empty(
    user_id: str, integration: OAuthIntegration, connected_account_id: str
) -> dict[str, str]:
    # Identity names the account; a profile-call failure must not void a grant
    # the user just completed, so the account is kept under a numbered label.
    try:
        return await fetch_account_identity(user_id, integration, connected_account_id)
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Could not read the connected account's identity",
            integration_id=integration.id,
            connected_account_id=connected_account_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return {}


def _same_identity(a: dict[str, str], b: dict[str, str]) -> bool:
    return bool(a) and a == b


def _workflow_trigger_names(integration: OAuthIntegration) -> list[str]:
    return [
        t.workflow_trigger_schema.slug
        for t in integration.associated_triggers
        if t.workflow_trigger_schema
    ]


async def resync_primary_bound_triggers(user_id: str, integration: OAuthIntegration) -> None:
    """Re-register the integration's workflow and todo triggers on the current primary account."""
    names = _workflow_trigger_names(integration)
    if not names:
        return
    await TriggerService.resync_user_workflow_triggers(user_id, names)
    await resync_subscriptions_for_trigger_names(
        user_id, set(names), AccountScope(account_id=None, every_account=True)
    )


async def _restore_account(
    user_id: str,
    integration: OAuthIntegration,
    record: UserIntegrationDocument,
    account: IntegrationAccount,
) -> AccountConnected:
    """Bring an account signed back in under its own id to life; its name and role stay."""
    if account.status == IntegrationStatus.CONNECTED:
        return AccountConnected(
            account=account, primary_changed=False, outcome=AccountConnectOutcome.ALREADY_CONNECTED
        )
    identity = await _identity_or_empty(user_id, integration, account.connected_account_id)
    others = [a for a in record.accounts if a is not account]
    if not identity or _same_identity(account.identity, identity):
        update: dict[str, object] = {}
    else:
        # Signed in as someone else: the account is now that person.
        twin = next((a for a in others if _same_identity(a.identity, identity)), None)
        if twin is not None:
            await remove_account(user_id, integration.id, account.id)
            log.set_ns("integration_account", outcome="reconnected_as_existing")
            return AccountConnected(
                account=twin,
                primary_changed=record.primary_account_id == account.id,
                outcome=AccountConnectOutcome.ALREADY_CONNECTED,
            )
        update = {
            "identity": identity,
            "label": account_label(integration, identity, {a.label for a in others}),
            "nickname": None,
        }
    # One conditional write decides the publisher: a concurrent callback that read the same
    # expired account matches nothing here and reports the connect the winner already made.
    saved = await transition_account(
        user_id,
        integration.id,
        account.id,
        guard={"status": {"$ne": IntegrationStatus.CONNECTED}},
        updates={
            **update,
            "status": IntegrationStatus.CONNECTED,
            "expired_at": None,
            "expired_reason": None,
        },
    )
    if saved is None:
        fresh = await get_account_record(user_id, integration.id)
        current = fresh.find_account(account.id) if fresh else None
        if current is None:
            raise LookupError(f"Account {account.id} vanished while it was being reconnected")
        return AccountConnected(
            account=current, primary_changed=False, outcome=AccountConnectOutcome.ALREADY_CONNECTED
        )
    restored = saved.find_account(account.id)
    if restored is None:
        raise LookupError(f"Account {account.id} vanished while it was being reconnected")
    log.set_ns("integration_account", outcome="restored", identity_changed=bool(update))
    return AccountConnected(
        account=restored,
        primary_changed=False,
        outcome=AccountConnectOutcome.RECONNECTED,
        primary_restored=saved.primary_account_id == account.id,
    )


async def record_connected_account(
    user_id: str, integration: OAuthIntegration, connected_account_id: str
) -> AccountConnected | AccountLimitReached:
    """Add a freshly authorized account, or let it supersede the account with the same identity."""
    record = await get_account_record(user_id, integration.id)
    accounts = list(record.accounts) if record else []
    previous_primary = record.primary_account_id if record else None

    existing = record.find_provider_account(connected_account_id) if record else None
    if record is not None and existing is not None:
        return await _restore_account(user_id, integration, record, existing)

    identity = await _identity_or_empty(user_id, integration, connected_account_id)
    superseded = next((a for a in accounts if _same_identity(a.identity, identity)), None)
    composio = get_composio_service()

    if superseded is None and len(accounts) >= MAX_ACCOUNTS_PER_INTEGRATION:
        await composio.delete_connected_account(connected_account_id)
        log.set_ns("integration_account", outcome="limit_reached", count=len(accounts))
        return AccountLimitReached(limit=MAX_ACCOUNTS_PER_INTEGRATION)

    # Same identity, same GAIA account: what refers to it outlives the provider account swap.
    account = IntegrationAccount(
        id=superseded.id if superseded else new_account_id(),
        connected_account_id=connected_account_id,
        identity=identity,
        label=account_label(
            integration, identity, {a.label for a in accounts if a is not superseded}
        ),
        nickname=superseded.nickname if superseded else None,
    )
    if superseded is not None:
        return await _swap_superseded_account(
            user_id, integration, account, superseded, previous_primary
        )
    return await _append_new_account(user_id, integration, account, previous_primary)


def _capture_account_added(
    user_id: str,
    integration_id: str,
    *,
    account_count: int,
    replaced: bool,
    has_identity: bool,
) -> None:
    """Emit the one account-added event every successful add or swap reports."""
    capture(
        UserId(user_id),
        IntegrationAccountAdded(
            integration_id=integration_id,
            account_count=account_count,
            replaced=replaced,
            has_identity=has_identity,
        ),
    )


async def _swap_superseded_account(
    user_id: str,
    integration: OAuthIntegration,
    account: IntegrationAccount,
    superseded: IntegrationAccount,
    previous_primary: str | None,
) -> AccountConnected:
    """Swap a superseded account onto its new provider grant in one conditional write.

    The write's own status decides RECONNECTED vs ALREADY_CONNECTED; of two racing
    callbacks exactly one swaps. The old grant is deleted after the swap commits, and
    a cleanup failure there is logged, not raised: delivery must not be lost.
    """
    # pragma: no mutate start — initial values overwritten by the first attempt
    swapped: UserIntegrationDocument | None = None
    outcome = AccountConnectOutcome.ALREADY_CONNECTED
    # pragma: no mutate end
    for guard, attempt_outcome in (
        (
            {
                "connected_account_id": superseded.connected_account_id,
                "status": {"$ne": IntegrationStatus.CONNECTED},
            },
            AccountConnectOutcome.RECONNECTED,
        ),
        (
            {
                "connected_account_id": superseded.connected_account_id,
                "status": IntegrationStatus.CONNECTED,
            },
            AccountConnectOutcome.ALREADY_CONNECTED,
        ),
    ):
        swapped = await transition_account(
            user_id,
            integration.id,
            superseded.id,
            guard=guard,
            updates={
                "connected_account_id": account.connected_account_id,
                "identity": account.identity,
                "label": account.label,
                "status": IntegrationStatus.CONNECTED,
                "expired_at": None,
                "expired_reason": None,
            },
        )
        if swapped is not None:
            outcome = attempt_outcome
            break
    if swapped is None:
        fresh = await get_account_record(user_id, integration.id)
        current = fresh.find_account(superseded.id) if fresh else None
        if current is None:
            raise LookupError(f"Account {superseded.id} vanished while it was being reconnected")
        return AccountConnected(
            account=current,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
        )
    # The swap is committed, so a failed upstream cleanup must not lose the delivery:
    # a retry would read CONNECTED and never publish this connect again.
    try:
        await get_composio_service().delete_connected_account(superseded.connected_account_id)
    except Exception as e:
        log.error(
            "integration_account.old_grant_delete_failed",
            integration_id=integration.id,
            account_id=superseded.id,
            error=str(e),
            error_type=type(e).__name__,
            exc_info=True,
        )
    log.set_ns(
        "integration_account",
        outcome="replaced",
        count=len(swapped.accounts),
        is_primary=swapped.primary_account_id == superseded.id,
    )
    _capture_account_added(
        user_id,
        integration.id,
        account_count=len(swapped.accounts),
        replaced=True,
        has_identity=bool(account.identity),
    )
    restored = swapped.find_account(superseded.id)
    if restored is None:
        raise LookupError(f"Account {superseded.id} vanished while it was being reconnected")
    return AccountConnected(
        account=restored,
        primary_changed=swapped.primary_account_id != previous_primary,
        outcome=outcome,
        primary_restored=previous_primary == superseded.id,
    )


async def _append_new_account(
    user_id: str,
    integration: OAuthIntegration,
    account: IntegrationAccount,
    previous_primary: str | None,
) -> AccountConnected:
    """Append a brand-new account unless its provider account is already recorded.

    The append is conditional on the provider account being absent, so two callbacks
    for the same new account store one account and only its creator publishes as ADDED.
    """
    saved = await append_account_if_absent(user_id, integration.id, account)
    winner = saved.find_provider_account(account.connected_account_id)
    if winner is None:
        raise LookupError(f"Account {account.id} vanished while it was being added")
    if winner.id != account.id:
        return AccountConnected(
            account=winner,
            primary_changed=False,
            outcome=AccountConnectOutcome.ALREADY_CONNECTED,
        )
    log.set_ns(
        "integration_account",
        outcome="added",
        count=len(saved.accounts),
        is_primary=saved.primary_account_id == account.id,
    )
    _capture_account_added(
        user_id,
        integration.id,
        account_count=len(saved.accounts),
        replaced=False,
        has_identity=bool(account.identity),
    )
    return AccountConnected(
        account=winner,
        primary_changed=saved.primary_account_id != previous_primary,
        outcome=AccountConnectOutcome.ADDED,
    )


def composio_integration(integration_id: str) -> OAuthIntegration:
    integration = get_integration_by_id(integration_id)
    if integration is None or integration.composio_config is None:
        raise AppError(
            message="This integration does not support multiple accounts",
            status_code=404,
            meta={"integration_id": integration_id},
        )
    return integration


async def _require_record(user_id: str, integration_id: str) -> UserIntegrationDocument:
    record = await get_account_record(user_id, integration_id)
    if record is None or not record.accounts:
        raise AppError(
            message="This integration has no connected accounts",
            status_code=404,
            meta={"integration_id": integration_id},
        )
    return record


def _require_account(record: UserIntegrationDocument, account_id: str) -> IntegrationAccount:
    account = record.find_account(account_id)
    if account is None:
        raise _account_not_found(record.integration_id, account_id)
    return account


def _account_not_found(integration_id: str, account_id: str) -> AppError:
    return AppError(
        message="Account not found on this integration",
        status_code=404,
        meta={"integration_id": integration_id, "account": account_id},
    )


async def _set_primary_account(
    user_id: str, integration_id: str, account_id: str
) -> UserIntegrationDocument:
    integration = composio_integration(integration_id)
    record = await _require_record(user_id, integration_id)
    if _require_account(record, account_id).status != IntegrationStatus.CONNECTED:
        raise AppError(
            message="Reconnect this account before making it primary",
            status_code=409,
            meta={"integration_id": integration_id},
        )
    if record.primary_account_id == account_id:
        return record
    # Purge before the commit: a purge failure leaves the primary unchanged
    # and the promotion retryable instead of stranded behind the early return.
    await purge_doc_create_claims(user_id, integration_id)
    saved = await save_accounts(user_id, integration_id, record.accounts, account_id)
    await resync_primary_bound_triggers(user_id, integration)
    capture(
        UserId(user_id),
        IntegrationPrimaryChanged(
            integration_id=integration_id, account_count=len(record.accounts)
        ),
    )
    return saved


async def _rename_account(
    user_id: str, integration_id: str, account_id: str, nickname: str | None
) -> UserIntegrationDocument:
    composio_integration(integration_id)
    _require_account(await _require_record(user_id, integration_id), account_id)
    cleaned = (nickname or "").strip() or None
    saved = await set_account_nickname(user_id, integration_id, account_id, cleaned)
    if saved is None:
        # Removed between the check above and this write.
        raise _account_not_found(integration_id, account_id)
    capture(
        UserId(user_id),
        IntegrationAccountRenamed(integration_id=integration_id, cleared=cleaned is None),
    )
    return saved


async def list_accounts(user_id: str, integration_id: str) -> UserIntegrationDocument | None:
    composio_integration(integration_id)
    return await get_account_record(user_id, integration_id)


async def update_account(
    user_id: str,
    integration_id: str,
    account_id: str,
    *,
    nickname: str | None = None,
    rename: bool = False,
    make_primary: bool = False,
) -> UserIntegrationDocument:
    """Rename and/or promote one account; with neither, return the record unchanged."""
    record = await _require_record(user_id, integration_id)
    if rename:
        record = await _rename_account(user_id, integration_id, account_id, nickname)
    if make_primary:
        record = await _set_primary_account(user_id, integration_id, account_id)
    return record


async def remove_account(
    user_id: str, integration_id: str, account_id: str
) -> UserIntegrationDocument | None:
    """Revoke one account; the oldest live one takes over as primary. None when it was the last."""
    integration = composio_integration(integration_id)
    record = await _require_record(user_id, integration_id)
    target = _require_account(record, account_id)
    remaining = [a for a in record.accounts if a.id != account_id]
    removed = IntegrationAccountRemoved(integration_id=integration_id, account_count=len(remaining))
    if not remaining:
        # The last account out is a full disconnect: every stale Composio account goes too.
        await disconnect_integration(user_id, integration_id)
        capture(UserId(user_id), removed)
        return None

    await get_composio_service().delete_connected_account(target.connected_account_id)
    primary = pick_primary(remaining, record.primary_account_id)
    saved = await save_accounts(user_id, integration_id, remaining, primary)
    capture(UserId(user_id), removed)
    if primary != record.primary_account_id:
        await resync_primary_bound_triggers(user_id, integration)
    return saved
