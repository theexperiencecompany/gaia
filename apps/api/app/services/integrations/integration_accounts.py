"""A user's connected accounts on a Composio integration: which exist, which is primary, which one a call means."""

from collections.abc import Mapping

from app.config.oauth_config import get_integration_by_tool_slug, get_integration_by_toolkit
from app.constants.cache import USER_INTEGRATION_CACHE_PATTERNS
from app.constants.integrations import MAX_ACCOUNTS_PER_INTEGRATION, IntegrationStatus
from app.db.repositories.user_integrations import user_integration_repository
from app.decorators.caching import CacheInvalidator
from app.models.integration_models import (
    IntegrationAccount,
    UserIntegrationDocument,
)
from app.models.webhook_models import TriggerEventAccount
from app.utils.errors import AppError, IntegrationNotConnectedError


def derive_status(accounts: list[IntegrationAccount]) -> IntegrationStatus:
    """Report connected while any account works, expired once every account has died."""
    if any(a.status == IntegrationStatus.CONNECTED for a in accounts):
        return IntegrationStatus.CONNECTED
    return IntegrationStatus.EXPIRED if accounts else IntegrationStatus.CREATED


def pick_primary(accounts: list[IntegrationAccount], current: str | None) -> str | None:
    """Keep the current primary while it exists; otherwise the oldest live account, then the oldest."""
    if any(a.id == current for a in accounts):
        return current
    live = [a for a in accounts if a.status == IntegrationStatus.CONNECTED]
    pool = live or accounts
    return pool[0].id if pool else None


def match_account(record: UserIntegrationDocument, name: str) -> IntegrationAccount | None:
    """Find the account a name refers to by its id, label, nickname or any identity value."""
    wanted = name.strip().casefold()
    for account in record.accounts:
        names = {account.id, account.label, account.display_name, *account.identity.values()}
        if wanted in {n.strip().casefold() for n in names if n}:
            return account
    return None


def describe_account(account: IntegrationAccount, primary_id: str | None) -> str:
    """One account as the agent sees it: its names, then its id and default/expired tags."""
    # Quoted, so a model passing one as `account` copies the name and not the tags after it.
    # A nickname hides the address the user may name the account by, so both are names.
    names = [account.display_name, *([account.label] if account.nickname else [])]
    tags = [f"id {account.id}"]
    if account.id == primary_id:
        tags.append("default")
    if account.status != IntegrationStatus.CONNECTED:
        tags.append("expired")
    return " or ".join(f'"{name}"' for name in names) + f" ({', '.join(tags)})"


def at_account_limit(record: UserIntegrationDocument | None) -> bool:
    """Whether adding another account must be refused; an expired one counts until removed."""
    return record is not None and len(record.accounts) >= MAX_ACCOUNTS_PER_INTEGRATION


def primary_account(record: UserIntegrationDocument) -> IntegrationAccount | None:
    if record.primary_account_id is None:
        return None
    return record.find_account(record.primary_account_id)


async def get_account_record(user_id: str, integration_id: str) -> UserIntegrationDocument | None:
    return await user_integration_repository.get_for_user(user_id, integration_id)


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def save_accounts(
    user_id: str,
    integration_id: str,
    accounts: list[IntegrationAccount],
    primary_account_id: str | None,
    expired_reason: str | None = None,
) -> UserIntegrationDocument:
    """Persist the account set; the integration status is derived from it, never passed in."""
    return await user_integration_repository.save_accounts(
        user_id,
        integration_id,
        accounts=accounts,
        primary_account_id=primary_account_id,
        status=derive_status(accounts),
        expired_reason=expired_reason,
    )


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def set_account_nickname(
    user_id: str, integration_id: str, account_id: str, nickname: str | None
) -> UserIntegrationDocument | None:
    """Name one account without rewriting the others; None when the record lacks it."""
    return await user_integration_repository.set_account_nickname(
        user_id, integration_id, account_id, nickname
    )


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def append_account_if_absent(
    user_id: str, integration_id: str, account: IntegrationAccount
) -> UserIntegrationDocument:
    """Append a new account unless its provider account is already recorded; return the record."""
    return await user_integration_repository.append_account_if_absent(
        user_id, integration_id, account
    )


@CacheInvalidator(key_patterns=USER_INTEGRATION_CACHE_PATTERNS)
async def transition_account(
    user_id: str,
    integration_id: str,
    account_id: str,
    *,
    guard: Mapping[str, object],
    updates: Mapping[str, object],
) -> UserIntegrationDocument | None:
    """Transition one account under its guard in one write; None when the guard no longer holds."""
    return await user_integration_repository.transition_account(
        user_id, integration_id, account_id, guard=guard, updates=updates
    )


async def list_account_records(user_id: str) -> list[UserIntegrationDocument]:
    """List the user's integrations that hold at least one account."""
    records = await user_integration_repository.list_for_user(user_id)
    return [r for r in records if r.accounts]


async def event_account(
    user_id: str, trigger_slug: str, connected_account_id: str
) -> TriggerEventAccount | None:
    """Tag a trigger event with the GAIA account it arrived on, and its name when there are several."""
    integration = get_integration_by_tool_slug(trigger_slug)
    if integration is None or not connected_account_id:
        return None
    record = await get_account_record(user_id, integration.id)
    account = record.find_provider_account(connected_account_id) if record else None
    if record is None or account is None:
        return None
    tagged = TriggerEventAccount(gaia_account_id=account.id)
    if len(record.accounts) > 1:
        tagged["gaia_account"] = account.display_name
    return tagged


def toolkit_not_connected(
    toolkit: str,
    why: str,
    *,
    grant_died: bool = False,
    meta: dict[str, object] | None = None,
) -> IntegrationNotConnectedError:
    """Build the not-connected error for a Composio toolkit, named after its GAIA integration."""
    integration = get_integration_by_toolkit(toolkit)
    return IntegrationNotConnectedError(
        integration_id=integration.id if integration else toolkit.lower(),
        integration_name=integration.name if integration else toolkit,
        why=why,
        toolkit=toolkit,
        grant_died=grant_died,
        meta=meta,
    )


async def primary_connected_account_id(user_id: str, toolkit: str) -> str:
    """Return the primary account's id for a toolkit; raise the reconnect error when it cannot act."""
    integration = get_integration_by_toolkit(toolkit)
    if integration is None:
        raise AppError(
            message=f"Unknown Composio toolkit: {toolkit}",
            why="No registered integration matches this toolkit slug",
            meta={"toolkit": toolkit},
        )
    record = await get_account_record(user_id, integration.id)
    account = primary_account(record) if record else None
    if account is None:
        raise toolkit_not_connected(toolkit, "This integration has no connected account")
    if account.status != IntegrationStatus.CONNECTED:
        raise toolkit_not_connected(
            toolkit,
            f"The primary {integration.name} account ({account.display_name}) expired",
        )
    return account.connected_account_id
