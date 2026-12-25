"""What asking for a deletion ends at once, one outbox row each: retried alone, and safe to run twice.

Each re-reads the request it belongs to and does nothing once it was taken back, so a restore
that beats the outbox keeps the subscription and the apps.
"""

from collections.abc import Awaitable, Callable, Mapping

from app.config.settings import settings
from app.constants.log_tags import LogTag
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.device_tokens import device_token_repository
from app.db.repositories.users import user_repository
from app.models.outbox_models import AccountDeletionTask, AccountDeletionWork
from app.models.payment_models import SubscriptionStatus
from app.models.user_models import AccountDeletionState, UserDocument
from app.services.account_deletion.billing import dodo_subscriptions
from app.services.account_deletion.ends import connected_apps, deletion_ends
from app.services.account_deletion.erase import unlink_chat_accounts
from app.services.conversation_stop_service import stop_conversation
from app.services.email import remove_marketing_contact, send_account_deletion_email
from app.services.email.providers import get_email_provider
from app.services.integrations.integration_connection_service import disconnect_integration
from app.services.integrations.integration_resolver import IntegrationResolver
from app.services.mcp.mcp_client import get_mcp_client
from app.services.payments.dodo_cancel import end_dodo_subscription
from app.services.payments.payment_service import payment_service
from app.utils.user_display import display_first_name
from shared.py.wide_events import log

_Task = Callable[[UserDocument, AccountDeletionWork], Awaitable[None]]


async def _end_subscription(user: UserDocument, _work: AccountDeletionWork) -> None:
    """Stop every renewal, keeping the days already paid for; one on hold has none, so it ends now."""
    failures: list[Exception] = []
    for subscription in await dodo_subscriptions(user.id):
        try:
            if subscription.status is SubscriptionStatus.ON_HOLD:
                await end_dodo_subscription(subscription)
            else:
                await payment_service.stop_renewal(subscription)
        except Exception as error:  # the others must still stop; raised below
            failures.append(error)
    if failures:
        raise ExceptionGroup("Dodo could still charge for a subscription", failures)


async def _disconnect(user_id: str, integration_id: str) -> None:
    resolved = await IntegrationResolver.resolve(integration_id)
    if resolved is not None and resolved.managed_by == "composio":
        await disconnect_integration(user_id, integration_id)
        return
    # Ends the access only: disconnect_integration would also delete a server the person added.
    await (await get_mcp_client(user_id)).disconnect(integration_id)


async def _disconnect_apps(user: UserDocument, _work: AccountDeletionWork) -> None:
    """Revoke GAIA's access to every app; each is tried even when another fails, and a repeat finds the rest."""
    failures: list[Exception] = []
    for app in await connected_apps(user.id):
        try:
            await _disconnect(user.id, app.integration_id)
        except Exception as error:  # the others must still lose access; raised below
            failures.append(error)
    if failures:
        raise ExceptionGroup("Some apps are still connected", failures)


async def _unlink_chats(user: UserDocument, _work: AccountDeletionWork) -> None:
    """Leave GAIA no way to message the person: no chat account and no phone to push to."""
    await device_token_repository.delete_for_user(user.id)
    await unlink_chat_accounts(user)


async def _stop_work(user: UserDocument, _work: AccountDeletionWork) -> None:
    for conversation_id in await conversation_repository.working_ids_for_user(user.id):
        await stop_conversation(conversation_id, user.id)


async def _leave_marketing(user: UserDocument, _work: AccountDeletionWork) -> None:
    """Take the person off the marketing list, whose broadcasts never pass the outbox.

    A restore does not add them back: the contact held whether they had opted out.
    """
    await remove_marketing_contact(user.email)


async def _tell_owner(user: UserDocument, work: AccountDeletionWork) -> None:
    if not await get_email_provider().is_configured():
        if settings.deployment.enforces_plans:
            raise RuntimeError("No email provider is set up, so the owner was not told")
        log.info(f"{LogTag.MAIL} no email on this instance; the app said when it is erased")
        return
    deletion: AccountDeletionState | None = user.deletion
    if deletion is None:
        return
    await send_account_deletion_email(
        user_name=display_first_name(user),
        user_email=user.email,
        user_id=user.id,
        requested_at=work.requested_at,
        erase_after=deletion.erase_after,
        ends=await deletion_ends(user.id),
    )


_TASKS: Mapping[AccountDeletionTask, _Task] = {
    AccountDeletionTask.END_SUBSCRIPTION: _end_subscription,
    AccountDeletionTask.DISCONNECT_APPS: _disconnect_apps,
    AccountDeletionTask.UNLINK_CHATS: _unlink_chats,
    AccountDeletionTask.STOP_WORK: _stop_work,
    AccountDeletionTask.LEAVE_MARKETING: _leave_marketing,
    AccountDeletionTask.TELL_OWNER: _tell_owner,
}


async def run_deletion_work(work: AccountDeletionWork) -> None:
    """Do one task of a deletion that still stands."""
    if not await account_deletion_repository.is_request(work.user_id, work.requested_at):
        log.info(f"{LogTag.WORKER} deletion taken back; nothing to do", task=work.task.value)
        return
    user = await user_repository.get(work.user_id)
    if user is not None:
        await _TASKS[work.task](user, work)
