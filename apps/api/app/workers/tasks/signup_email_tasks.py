"""Signup's welcome email, as a durable ARQ job plus its recovery sweep.

Running it in-process fire-and-forget left it ownerless: an API restart mid-send dropped it
with no failure log. The stamp on the user makes a re-run a no-op, and a per-user job id
collapses duplicate enqueues.

An enqueue that never reached Redis leaves the stamp missing; the sweep finishes those later.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.constants.email import (
    SIGNUP_EMAIL_SWEEP_LOOKBACK_DAYS,
    SIGNUP_EMAIL_SWEEP_MAX_USERS_PER_RUN,
    WELCOME_EMAIL_RESEND_WINDOW,
)
from app.constants.log_tags import LogTag
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.services.email import send_welcome_email
from app.services.email.signup_delivery import enqueue_signup_emails
from app.utils.redis_utils import RedisPoolManager
from app.workers.task_envelope import ArqJobContext
from shared.py.wide_events import UserContext, log

# Without it a call that never answers holds a worker slot for the job's whole 30 minutes.
SIGNUP_EMAIL_TIMEOUT_SECONDS = 10


@unit_of_work
async def _owe_welcome(user_id: str, email: str, signup_name: str | None) -> None:
    """Owe the welcome email and stamp it in one commit, so neither happens without the other."""
    await send_welcome_email(email, signup_name, user_id=user_id)
    await user_repository.stamp_welcome_email(user_id)


async def _send_welcome(user_id: str, email: str, signup_name: str | None) -> None:
    """Deliver the welcome email and stamp it; a failure is recorded, never raised."""
    try:
        async with asyncio.timeout(SIGNUP_EMAIL_TIMEOUT_SECONDS):
            await _owe_welcome(user_id, email, signup_name)
        log.info(f"{LogTag.OAUTH} Welcome email sent to new user", user={"id": user_id})
    except Exception as e:
        log.error(
            f"{LogTag.OAUTH} Failed to send welcome email to",
            user={"id": user_id},
            error=str(e),
            error_type=type(e).__name__,
        )


async def deliver_signup_emails(_ctx: ArqJobContext, user_id: str) -> str:
    """Send the welcome email if this user is still owed it.

    Only the user id is queued; reading the stored row keeps a sweep re-enqueue
    from disagreeing with signup on the address/name, and makes a re-run a no-op.
    """
    log.set(user=UserContext(id=user_id))
    user = await user_repository.get(user_id)
    if user is None:
        log.set(skipped=True)
        return f"skip {user_id}: no user row"
    if user.welcome_email_sent_at is not None:
        log.set(skipped=True)
        return f"skip {user_id}: the welcome email already landed"
    if datetime.now(UTC) - user.created_at > WELCOME_EMAIL_RESEND_WINDOW:
        log.set(skipped=True, welcome_email_abandoned=True)
        return f"skip {user_id}: too late for a welcome email"

    await _send_welcome(user_id, user.email, user.name)
    return f"Welcome email attempted for {user_id}"


async def sweep_undelivered_signup_emails(_ctx: ArqJobContext) -> str:
    """Re-enqueue the welcome email of anyone whose stamp is still missing.

    The safety net for the enqueue itself: a Redis hiccup during signup loses
    the job with nothing left behind but the user's un-stamped row, and this is
    what reads that row. The per-user job id dedups against a job already queued.
    """
    created_since = datetime.now(UTC) - timedelta(days=SIGNUP_EMAIL_SWEEP_LOOKBACK_DAYS)
    candidate_ids = await user_repository.find_undelivered_signup_ids(
        created_since, limit=SIGNUP_EMAIL_SWEEP_MAX_USERS_PER_RUN
    )

    pool = await RedisPoolManager.get_pool()
    enqueued = 0
    for user_id in candidate_ids:
        if await enqueue_signup_emails(pool, user_id) is not None:
            enqueued += 1

    log.set(signup_delivery_candidates=len(candidate_ids), enqueued=enqueued)
    return (
        f"sweep_undelivered_signup_emails enqueued {enqueued} "
        f"of {len(candidate_ids)} undelivered signup(s)"
    )
