"""The emailed way to claim a guest checkout: a signed link, and the jobs that send it.

The browser that paid holds its own token. This link covers a payer who closed that
browser or signed up on another device: it goes only to the email they paid with.
"""

from itsdangerous import BadSignature, URLSafeSerializer

from app.config.settings import settings
from app.constants.email import (
    GUEST_CLAIM_EMAIL_DELAYS,
    GUEST_CLAIM_EMAIL_JOB_ID_TEMPLATE,
    GUEST_CLAIM_EMAIL_TASK,
)
from app.models.payment_models import GUEST_CHECKOUT_RETURN_PATH
from app.utils.errors import AppError
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job

_SALT = "guest-checkout-claim"


def _serializer() -> URLSafeSerializer:
    """Sign with the email-link secret; the salt keeps these tokens apart from unsubscribe's."""
    if not settings.EMAIL_UNSUBSCRIBE_SECRET:
        raise AppError(
            message="Emailed checkout links are not configured.",
            why="The email link signing secret (EMAIL_UNSUBSCRIBE_SECRET) is missing.",
            fix="Set EMAIL_UNSUBSCRIBE_SECRET and retry.",
            status_code=503,
        )
    return URLSafeSerializer(settings.EMAIL_UNSUBSCRIBE_SECRET, salt=_SALT)


def build_guest_claim_url(payment_id: str) -> str:
    """Build the link that lets whoever opens it claim this payment's subscription."""
    token = _serializer().dumps(payment_id)
    return f"{settings.FRONTEND_URL}{GUEST_CHECKOUT_RETURN_PATH}?claim={token}"


def payment_id_from_claim_token(token: str) -> str | None:
    """Return the payment an emailed token was signed for, or None if it was not signed here."""
    try:
        payment_id = _serializer().loads(token)
    except BadSignature:
        return None
    return payment_id if isinstance(payment_id, str) else None


async def enqueue_guest_claim_emails(payment_id: str, subscription_id: str) -> None:
    """Queue the email and its reminders; each job checks the claim is still open before sending."""
    pool = await RedisPoolManager.get_pool()
    for attempt, delay in enumerate(GUEST_CLAIM_EMAIL_DELAYS, start=1):
        await enqueue_worker_job(
            pool,
            GUEST_CLAIM_EMAIL_TASK,
            payment_id,
            subscription_id,
            attempt,
            _job_id=GUEST_CLAIM_EMAIL_JOB_ID_TEMPLATE.format(
                payment_id=payment_id, attempt=attempt
            ),
            _defer_by=delay,
        )
