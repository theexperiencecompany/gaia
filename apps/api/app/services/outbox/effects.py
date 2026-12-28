"""What each outbox effect does, keyed by the effect its payload names.

Every effect must be safe to run twice: a drainer that dies after the effect but before it
records the outcome leaves the row to be claimed again once its lease lapses. Each one is
idempotent by construction (it re-reads state, or hands the provider or ARQ a key that drops
a repeat). An effect raises when it did not finish; the drain owns the retries.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TypeVar, overload

from app.config.settings import settings
from app.constants.email import PRO_SUBSCRIPTION_EMAIL_IDEMPOTENCY_KEY_TEMPLATE, EmailKind
from app.constants.outbox import OutboxEffect
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.users import user_repository
from app.db.timeline_rules import NotRecorded
from app.models.email_models import EmailMessage
from app.models.outbox_models import (
    AccountDeletionEmail,
    AccountDeletionWork,
    AppleEndedEmail,
    InboxDeskProvision,
    OutboundEmail,
    OutboxPayload,
    PaidPersonSync,
    ProviderAccountRevoke,
    SellerOverlap,
    SubscriptionAutomationSync,
    SubscriptionWelcomeEmail,
    SupportEmails,
    UserEmail,
)
from app.models.timeline_models import Outcome
from app.services.account_deletion.effects import run_deletion_work
from app.services.analytics_service import capture
from app.services.composio.composio_service import get_composio_service
from app.services.email import send_pro_subscription_email
from app.services.email.providers import get_email_provider
from app.services.email.support_delivery import send_support_emails
from app.services.payments.seller_overlap import settle_seller_overlap, tell_apple_ended
from app.services.payments.subscription_events import sync_paid_person_properties
from app.services.timeline.job import Work
from app.services.todos.day_review import queue_day_review_provision
from app.services.todos.inbox_desk import queue_inbox_desk_provision
from app.services.workflow.subscription_pause import SYNC_ACTIONS
from app.utils.user_display import display_first_name
from shared.py.analytics import Dedupe, UserId
from shared.py.analytics.catalog.platform_emails import PlatformEmailSent
from shared.py.wide_events import log

_P = TypeVar("_P", bound=OutboxPayload)

#: One effect's run, given the row's stored payload.
RunEffect = Callable[[Mapping[str, object]], Awaitable[Outcome | None]]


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
    await SYNC_ACTIONS[payload.sync](payload.user_id)


async def _queue_standing_todos(payload: InboxDeskProvision) -> None:
    """Open what GAIA keeps for every paying user: their Inbox desk and its own nightly day review."""
    await queue_day_review_provision(payload.user_id)
    await queue_inbox_desk_provision(payload.user_id)


async def _revoke_provider_account(payload: ProviderAccountRevoke) -> None:
    await get_composio_service().delete_connected_account(payload.connected_account_id)


@dataclass(frozen=True)
class Effect:
    """How one kind of row is run, and what it tells the user's timeline."""

    run: RunEffect
    timeline: Work | NotRecorded


@overload
def _effect(
    model: type[_P], run: Callable[[_P], Awaitable[Outcome]], timeline: Work
) -> tuple[OutboxEffect, Effect]: ...
@overload
def _effect(
    model: type[_P], run: Callable[[_P], Awaitable[None]], timeline: NotRecorded
) -> tuple[OutboxEffect, Effect]: ...
def _effect(
    model: type[_P],
    run: Callable[[_P], Awaitable[Outcome | None]],
    timeline: Work | NotRecorded,
) -> tuple[OutboxEffect, Effect]:
    """Pair model's effect with run, fed the stored payload validated back into model.

    An effect the user would want to know about declares Work and returns its Outcome.
    """

    async def validated(raw: Mapping[str, object]) -> Outcome | None:
        return await run(model.model_validate(raw))

    return model.effect, Effect(validated, timeline)


_AN_EMAIL = NotRecorded("the email is its own entry, written from its outbox row")

EFFECTS: dict[OutboxEffect, Effect] = {
    effect: declared
    for effect, declared in (
        _effect(SubscriptionWelcomeEmail, _send_welcome_email, _AN_EMAIL),
        _effect(
            SubscriptionAutomationSync,
            _sync_workflows,
            NotRecorded("each thing it pauses or resumes is recorded"),
        ),
        _effect(
            InboxDeskProvision,
            _queue_standing_todos,
            NotRecorded("the todos it makes are recorded"),
        ),
        _effect(
            PaidPersonSync, sync_paid_person_properties, NotRecorded("our analytics, not theirs")
        ),
        _effect(
            SellerOverlap, settle_seller_overlap, NotRecorded("the plan it settles is recorded")
        ),
        _effect(AppleEndedEmail, tell_apple_ended, _AN_EMAIL),
        _effect(SupportEmails, send_support_emails, _AN_EMAIL),
        _effect(OutboundEmail, _send_email, _AN_EMAIL),
        _effect(
            ProviderAccountRevoke,
            _revoke_provider_account,
            NotRecorded("clean-up after an app was reconnected, which is recorded"),
        ),
        _effect(
            AccountDeletionWork,
            run_deletion_work,
            NotRecorded("the timeline goes with the account"),
        ),
        _effect(AccountDeletionEmail, _send_deletion_email, _AN_EMAIL),
    )
}
_UNHANDLED = set(OutboxEffect) - EFFECTS.keys()
if _UNHANDLED:
    raise RuntimeError(f"outbox effects with no handler: {sorted(_UNHANDLED)}")
