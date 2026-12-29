"""Erase one account from every store that holds anything of it.

Billing ends first, or nothing is erased. After it, every step is safe to repeat and every step is
tried even when another failed. The Postgres rows go last, in one transaction with what is kept,
the anonymous summary and the Apple purchases the account used: they hold what a repeat needs
(the sandbox ids, the file URLs, what deleted chats still owe, the record that the account waits),
so a step that failed is found and done again. The WorkOS login goes just before them. The account
is locked while its row stands, so signing in again meanwhile opens nothing.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from e2b import AsyncSandbox
from workos.exceptions import NotFoundException

from app.config.settings import settings
from app.config.workos import get_async_workos_client
from app.constants.log_tags import LogTag
from app.constants.platform_links import Platform
from app.constants.providers import CredentialProviderName
from app.db.redis import redis_cache
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.browser_tasks import browser_task_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.deleted_account_summaries import deleted_account_summary_repository
from app.db.repositories.e2b_sandboxes import e2b_sandbox_repository
from app.db.repositories.files import file_repository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.link_reports import link_report_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.spent_apple_purchases import spent_apple_purchase_repository
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.support_requests import support_request_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.payment_models import PaymentHistoryEntry, PlanType
from app.models.user_models import UserDocument
from app.services.account_deletion.summary import (
    LeavingAccount,
    profession_of,
    region_of,
    summarise,
)
from app.services.account_deletion.trackers import forget_langfuse_traces, forget_posthog_person
from app.services.blob_store import delete_each, delete_owner_blobs
from app.services.browser.screenshots import delete_step_screenshots
from app.services.composio.composio_service import get_composio_service
from app.services.conversation_service import delete_checkpoint_threads
from app.services.deleted_chats import delete_leftovers
from app.services.email import forget_recipient
from app.services.payments.dodo_cancel import cancel_all_for_deletion
from app.services.payments.payment_service import payment_service
from app.services.platform_link_service import PlatformLinkService, linked_platforms_of, stored_link
from app.services.providers.provider_credentials_service import resolve as resolve_provider
from app.services.sandbox.local_sandbox import MemorylessDockerSandbox, get_local_sandbox
from app.services.storage import delete_user_workspace
from app.utils.auth_utils import bot_user_cache_key
from shared.py.wide_events import log

#: Keys read per scan round trip and deleted per command.
REDIS_BATCH = 1000
#: Dodo's largest page: the payments of one subscription a summary adds up.
PAYMENTS_READ = 100


#: The step before every other: a refusal here leaves the whole account in place.
BILLING_STEP = "subscription"


class ErasureIncompleteError(Exception):
    """Some steps failed, so the account's rows stay for the next run; failures names each by step."""

    def __init__(self, failures: Mapping[str, Exception]) -> None:
        self.failures = failures
        super().__init__(
            "; ".join(f"{step}: {type(e).__name__}: {e}" for step, e in failures.items())
        )


@dataclass(frozen=True)
class Step:
    """One store's part of an erasure."""

    name: str
    run: Callable[[UserDocument], Awaitable[object]]


async def _revoke_apps(user: UserDocument) -> None:
    if await resolve_provider(CredentialProviderName.COMPOSIO):
        await get_composio_service().delete_every_connected_account(user.id)


async def unlink_chat_accounts(user: UserDocument) -> None:
    """Unlink every chat account, which ends its bot sessions and gives an iMessage number back."""
    for platform in linked_platforms_of(user):
        await PlatformLinkService.unlink_account(user.id, platform)


async def _kill_sandboxes(user: UserDocument) -> None:
    e2b = await resolve_provider(CredentialProviderName.E2B)
    for sandbox_id in await e2b_sandbox_repository.sandbox_ids_for_user(user.id):
        await AsyncSandbox.kill(
            sandbox_id, api_key=e2b.api_key if e2b else None, domain=settings.E2B_DOMAIN
        )
    if settings.deployment.local_code_sandbox:
        await get_local_sandbox(user.id).kill()
        await MemorylessDockerSandbox(user.id).kill()


async def _delete_blobs(user: UserDocument) -> None:
    await delete_owner_blobs(
        user.id,
        {
            *([user.picture] if user.picture else []),
            *await file_repository.urls_for_user(user.id),
            *await support_request_repository.attachment_urls_for_user(user.id),
            *await conversation_repository.image_urls_for_user(user.id),
        },
    )


async def _finish_deleted_chats(user: UserDocument) -> None:
    """Delete what chats deleted before the account still owe: only the outbox names it, and that goes too."""
    owed = await outbox_repository.unfinished_deleted_chats(user.id)
    await delete_each(owed, delete_leftovers)


async def _delete_screenshots(user: UserDocument) -> None:
    await delete_step_screenshots(
        {
            *await browser_task_repository.screenshot_urls(user.id),
            *await conversation_repository.step_screenshot_urls(user.id),
        }
    )


async def _delete_checkpoints(user: UserDocument) -> None:
    await delete_checkpoint_threads(await conversation_repository.ids_for_user(user.id))


async def _delete_workspace(user: UserDocument) -> None:
    await delete_user_workspace(user.id)


async def _forget_emails(user: UserDocument) -> None:
    keys = await outbox_repository.email_keys_naming(user.id, user.email)
    await forget_recipient(user.email, keys)


async def _forget_in_posthog(user: UserDocument) -> None:
    await forget_posthog_person(user.id)


async def _forget_in_langfuse(user: UserDocument) -> None:
    await forget_langfuse_traces(user.id)


async def _delete_login(user: UserDocument) -> None:
    if settings.deployment.local_auth:
        return
    logins = get_async_workos_client().user_management
    for login in (await logins.list_users(email=user.email)).data:
        try:
            await logins.delete_user(login.id)
        except NotFoundException:
            log.info(f"{LogTag.WORKER} login was already gone", user={"id": user.id})


async def delete_redis_keys(user: UserDocument) -> None:
    """Delete every key naming the user: by their id, or by a linked chat account's."""
    client = redis_cache.client
    keys = [key async for key in client.scan_iter(match=f"*{user.id}*", count=REDIS_BATCH)]
    keys += [
        bot_user_cache_key(platform, link.id)
        for platform in Platform.values()
        if (link := stored_link(user, platform)) is not None and link.id
    ]
    for start in range(0, len(keys), REDIS_BATCH):
        await client.delete(*keys[start : start + REDIS_BATCH])


#: Outside access is cut first and the login goes last.
STEPS: Final = (
    Step("composio", _revoke_apps),
    Step("chat_accounts", unlink_chat_accounts),
    Step("sandbox", _kill_sandboxes),
    Step("deleted_chats", _finish_deleted_chats),
    Step("files", _delete_blobs),
    Step("screenshots", _delete_screenshots),
    Step("checkpoints", _delete_checkpoints),
    Step("juicefs", _delete_workspace),
    Step("emails", _forget_emails),
    Step("posthog", _forget_in_posthog),
    Step("langfuse", _forget_in_langfuse),
    Step("redis", delete_redis_keys),
    Step("workos", _delete_login),
)


async def erase_account(user: UserDocument) -> None:
    """Erase the account everywhere, keeping only what names nobody; raise ErasureIncompleteError to be run again."""
    try:
        await cancel_all_for_deletion(user.id)
    except Exception as error:
        # Nothing may go while Dodo could still charge: the rows name what it charges for.
        raise ErasureIncompleteError({BILLING_STEP: error}) from error
    payments = await payment_service.get_payment_history(user.id, limit=PAYMENTS_READ)
    failures: dict[str, Exception] = {}
    for step in STEPS:
        try:
            await step.run(user)
        except Exception as error:  # the other stores must still be emptied; raised below
            failures[step.name] = error
            log.warning(
                f"{LogTag.WORKER} Account erasure step failed",
                step=step.name,
                user={"id": user.id},
                error=str(error),
                error_type=type(error).__name__,
            )
    if failures:
        raise ErasureIncompleteError(failures)
    await _replace_with_summary(user, payments)
    # Reading the account above, and dropping its cache, wrote keys naming it again.
    await delete_redis_keys(user)


@unit_of_work
async def _replace_with_summary(user: UserDocument, payments: list[PaymentHistoryEntry]) -> None:
    """Write the summary and delete every row, together; a run that finds the account gone writes nothing."""
    if not await user_repository.lock(user.id):
        return
    requests = await support_request_repository.delete_for_requester(
        user_id=user.id, email=user.email
    )
    leaving = await _leaving(user, contacted_support=requests > 0)
    preferences = user.onboarding.preferences if user.onboarding else None
    await deleted_account_summary_repository.create(
        summarise(
            leaving,
            await deleted_account_summary_repository.usage_of(user.id, leaving.left_at),
            await deleted_account_summary_repository.accounts_sharing(
                profession=profession_of(preferences.profession if preferences else None).value,
                region=region_of(user.timezone).value,
                heard_from=(preferences.heard_from if preferences else None),
            ),
            await subscription_repository.list_for_user(user.id),
            payments,
        )
    )
    await outbox_repository.delete_emails_naming(user.id, user.email)
    await link_report_repository.delete_by_reporter(user.id)
    await integration_repository.delete_private_of(user.id)
    await spent_apple_purchase_repository.spend_all_of(user.id)
    await user_repository.delete(user.id)


async def _leaving(user: UserDocument, *, contacted_support: bool) -> LeavingAccount:
    """Read what the account had when it asked to go; one an operator erases never asked, so what it has now."""
    asked = await account_deletion_repository.get(user.id)
    if asked is not None:
        return LeavingAccount(
            user=user,
            left_at=asked.requested_at,
            plan=asked.plan,
            connected_apps=asked.connected_apps,
            contacted_support=contacted_support,
        )
    subscriptions = await subscription_repository.list_for_user(user.id)
    now = datetime.now(UTC)
    return LeavingAccount(
        user=user,
        left_at=now,
        plan=PlanType.PRO if subscriptions else PlanType.FREE,
        connected_apps=[
            integration.integration_id
            for integration in await user_integration_repository.list_for_user(user.id)
        ],
        contacted_support=contacted_support,
    )
