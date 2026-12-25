"""What each outbox effect does, keyed by the effect its payload names.

Every effect must be safe to run twice: a drainer that dies after the effect but before it
records the outcome leaves the row to be claimed again once its lease lapses. Each one is
idempotent by construction (it re-reads state, or hands the provider or ARQ a key that drops
a repeat). An effect raises when it did not finish; the drain owns the retries.
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

from app.config.settings import settings
from app.constants.email import PRO_SUBSCRIPTION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE, EmailKind
from app.constants.outbox import OutboxEffect
from app.constants.payments import SubscriptionTaskSync
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.users import user_repository
from app.models.email_models import EmailMessage
from app.models.outbox_models import (
    AccountDeletionEmail,
    AccountDeletionWork,
    AppleEndedEmail,
    ApprovalAnswer,
    InboxDeskProvision,
    MarketingContactRemoval,
    OutboundEmail,
    OutboxPayload,
    PaidPersonSync,
    ProviderAccountRevoke,
    SellerOverlap,
    SubscriptionAutomationSync,
    SubscriptionWelcomeEmail,
    SupportEmails,
    TaskAsksWithdrawal,
    TaskDraftSend,
    TaskHeldResults,
    TaskListenerSync,
    TaskMessage,
    TaskOffer,
    TaskReminder,
    TaskRunStart,
    TellOwed,
    UserEmail,
)
from app.services.account_deletion.effects import run_deletion_work
from app.services.analytics_service import capture
from app.services.briefing.held import release_held_items
from app.services.composio.composio_service import get_composio_service
from app.services.conversation.tell_queue import tell_user
from app.services.email import remove_marketing_contact, send_pro_subscription_email
from app.services.email.providers import get_email_provider
from app.services.email.support_delivery import send_support_emails
from app.services.hil.ledger_decide import withdraw_asks_of_finished_task
from app.services.payments.seller_overlap import settle_seller_overlap, tell_apple_ended
from app.services.payments.subscription_events import sync_paid_person_properties
from app.services.tasks.allowing import give_held_answer
from app.services.tasks.desk import queue_inbox_desk_provision
from app.services.tasks.engine.circumstances import plan_lapsed, plan_restored
from app.services.tasks.engine.delivering import send_message
from app.services.tasks.engine.jobs import enqueue_run
from app.services.tasks.engine.telling import remind
from app.services.tasks.jobs.mail_thread.sending import send_held
from app.services.tasks.listeners import sync_listener
from app.services.tasks.offering import offer_help
from app.utils.user_display import display_first_name
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.platform_emails import PlatformEmailSent
from shared.py.wide_events import log

_P = TypeVar("_P", bound=OutboxPayload)

#: One effect's run, given the row's stored payload.
RunEffect = Callable[[Mapping[str, object]], Awaitable[None]]


async def _send_welcome_email(payload: SubscriptionWelcomeEmail) -> None:
    """Welcome the new subscriber; a user with no address has nobody to welcome."""
    user = await user_repository.get(payload.user_id)
    if user is None or not user.email:
        return
    await send_pro_subscription_email(
        user_name=display_first_name(user) or "User",
        user_email=user.email,
        user_id=payload.user_id,
        idempotency_key=PRO_SUBSCRIPTION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE.format(
            subscription_id=payload.subscription_id
        ),
    )


async def _hand_over(message: EmailMessage, about: UserEmail | None) -> None:
    """Hand the email to the provider; a development instance keeps mail to strangers to itself."""
    if not settings.deployment.emails_anyone and not (
        settings.EMAIL_TEST_RECIPIENTS.issuperset(message.to)
    ):
        log.info("email.kept_in_development", subject=message.subject)
        return
    taken = await get_email_provider().send(message)
    if taken and about is not None:
        capture(
            UserId(about.user_id),
            PlatformEmailSent(kind=about.kind.value, step=about.step),
            Dedupe(key=message.idempotency_key, occurred_at=about.owed_at),
        )


async def _send_email(payload: OutboundEmail) -> None:
    await _hand_over(payload.message, payload.about)


async def _send_deletion_email(payload: AccountDeletionEmail) -> None:
    """Send it while the request still stands: a restored account must not hear it will be erased."""
    if await account_deletion_repository.is_request(payload.user_id, payload.requested_at):
        about = UserEmail(
            user_id=payload.user_id,
            kind=EmailKind.ACCOUNT,
            step=None,
            owed_at=payload.requested_at,
        )
        await _hand_over(payload.message, about)


async def _sync_workflows(payload: SubscriptionAutomationSync) -> None:
    """Move the user's automation the way the billing change said; each direction re-reads what is left."""
    if payload.sync is SubscriptionTaskSync.PAUSE:
        await plan_lapsed(payload.user_id)
    else:
        await plan_restored(payload.user_id)


async def _queue_inbox_desk(payload: InboxDeskProvision) -> None:
    await queue_inbox_desk_provision(payload.user_id)


async def _revoke_provider_account(payload: ProviderAccountRevoke) -> None:
    await get_composio_service().delete_connected_account(payload.connected_account_id)


async def _remove_marketing_contact(payload: MarketingContactRemoval) -> None:
    """Drop the address from the marketing list; a deleted account has none to drop."""
    user = await user_repository.get(payload.user_id)
    if user is None or not user.email:
        return
    await remove_marketing_contact(user.email)


async def _tell(payload: TellOwed) -> None:
    await tell_user(payload.tell)


async def _tell_what_was_held(payload: TaskHeldResults) -> None:
    await release_held_items(payload.user_id, task_ids=[payload.task_id])


async def _hand_over_run(payload: TaskRunStart) -> None:
    await enqueue_run(payload.run_id, payload.queue)


def _effect(
    model: type[_P], run: Callable[[_P], Awaitable[None]]
) -> tuple[OutboxEffect, RunEffect]:
    """Pair model's effect with run, fed the stored payload validated back into model."""

    async def validated(raw: Mapping[str, object]) -> None:
        await run(model.model_validate(raw))

    return model.effect, validated


EFFECTS: dict[OutboxEffect, RunEffect] = dict(
    (
        _effect(SubscriptionWelcomeEmail, _send_welcome_email),
        _effect(SubscriptionAutomationSync, _sync_workflows),
        _effect(InboxDeskProvision, _queue_inbox_desk),
        _effect(PaidPersonSync, sync_paid_person_properties),
        _effect(SellerOverlap, settle_seller_overlap),
        _effect(AppleEndedEmail, tell_apple_ended),
        _effect(SupportEmails, send_support_emails),
        _effect(OutboundEmail, _send_email),
        _effect(ProviderAccountRevoke, _revoke_provider_account),
        _effect(TaskRunStart, _hand_over_run),
        _effect(TaskReminder, remind),
        _effect(TellOwed, _tell),
        _effect(TaskListenerSync, sync_listener),
        _effect(TaskOffer, offer_help),
        _effect(TaskHeldResults, _tell_what_was_held),
        _effect(TaskMessage, send_message),
        _effect(TaskAsksWithdrawal, withdraw_asks_of_finished_task),
        _effect(TaskDraftSend, send_held),
        _effect(ApprovalAnswer, give_held_answer),
        _effect(AccountDeletionWork, run_deletion_work),
        _effect(AccountDeletionEmail, _send_deletion_email),
        _effect(MarketingContactRemoval, _remove_marketing_contact),
    )
)
_UNHANDLED = set(OutboxEffect) - EFFECTS.keys()
if _UNHANDLED:
    raise RuntimeError(f"outbox effects with no handler: {sorted(_UNHANDLED)}")
