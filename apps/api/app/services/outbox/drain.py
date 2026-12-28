"""Run the outbox: claim the due rows, run each effect with no transaction open, and settle it.

A failed attempt runs again after a doubling backoff; the last one, or one that raised
EffectGivenUpError, lands the row in FAILED, logged as an error and counted under gaia_outbox_effect_total{outcome="failed"}, which the
gaia-outbox-effect-failed alert reads. The drain is the one place an effect's failure is
handled, so it catches every Exception an effect raises; a cancellation still propagates and
leaves the row leased, to be claimed again once the lease lapses.
"""

import asyncio
from collections import Counter
from datetime import timedelta

from app.constants.log_tags import LogTag
from app.constants.outbox import (
    OUTBOX_BATCH_SIZE,
    OUTBOX_EFFECT_TIMEOUT,
    OUTBOX_ERROR_MAX_CHARS,
    OUTBOX_LEASE,
    OUTBOX_MAX_ATTEMPTS,
    OUTBOX_RETRY_BASE,
    OUTBOX_RETRY_MAX,
    OutboxEffect,
    OutboxOutcome,
)
from app.constants.timeline import Who
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.outbox import outbox_repository
from app.db.timeline_context import caused_by
from app.models.outbox_models import OutboxDocument
from app.models.timeline_models import Outcome
from app.services.outbox.effects import EFFECTS
from app.services.outbox.errors import EffectGivenUpError
from app.services.outbox.metrics import OUTBOX_EFFECT_TOTAL
from app.services.timeline.failure import failure_of
from app.services.timeline.job import OpenJob, Work, WorkAttempt, open_work
from shared.py.wide_events import log

_NEVER_REPORTED = "every attempt ended without an outcome: the drainer died running it"


async def drain_outbox() -> Counter[OutboxOutcome]:
    """Claim one batch of due rows, run their effects concurrently, and return how each attempt ended."""
    claimed = await outbox_repository.claim_due(OUTBOX_BATCH_SIZE, OUTBOX_LEASE)
    return Counter(await asyncio.gather(*(_attempt(row) for row in claimed)))


async def _attempt(row: OutboxDocument) -> OutboxOutcome:
    opened = await _opened(row)
    if row.attempts > OUTBOX_MAX_ATTEMPTS:
        return await _settle_failure(row, EffectGivenUpError(_NEVER_REPORTED), opened)
    try:
        with caused_by(opened.key if opened else row.cause):
            ended = await _run(row)
    except Exception as error:
        return await _settle_failure(row, error, opened)
    if not await outbox_repository.complete(row.id, row.attempts):
        log.warning(
            f"{LogTag.WORKER} Outbox effect finished after its claim lapsed",
            outbox_id=row.id,
            effect=row.effect.value,
            attempt=row.attempts,
        )
    if opened is not None and ended is not None:
        await opened.end(ended)
    OUTBOX_EFFECT_TOTAL.labels(row.effect.value, OutboxOutcome.DONE.value).inc()
    return OutboxOutcome.DONE


async def _opened(row: OutboxDocument) -> OpenJob | None:
    """Open the row's timeline entry when its effect declares one; a retry is another try of it."""
    work = EFFECTS[row.effect].timeline
    if not isinstance(work, Work):
        return None
    attempt = WorkAttempt(
        run=row.id,
        who=row.started_by or Who.SYSTEM,
        cause=row.cause,
        timeout_seconds=OUTBOX_LEASE.total_seconds(),
    )
    return await open_work(work, row.payload, attempt, user_id=row.user_id)


async def _run(row: OutboxDocument) -> Outcome | None:
    async with asyncio.timeout(OUTBOX_EFFECT_TIMEOUT.total_seconds()):
        if await _withheld(row):
            log.info(f"{LogTag.MAIL} Email to a locked account not sent", outbox_id=row.id)
            return None
        return await EFFECTS[row.effect].run(row.payload)


async def _withheld(row: OutboxDocument) -> bool:
    """Whether the row is an email to an account waiting to be erased, however long ago it was owed.

    Read from Postgres on every attempt, never the cached user, so an email that goes out was let
    through before the lock committed. A withheld one is settled: a restore does not send it late.
    """
    if row.effect is not OutboxEffect.EMAIL or row.user_id is None:
        return False
    return await account_deletion_repository.get(row.user_id) is not None


def retry_delay(attempt: int) -> timedelta:
    """Return the wait before the attempt after attempt: OUTBOX_RETRY_BASE doubled per attempt, capped."""
    return min(OUTBOX_RETRY_BASE * (1 << (attempt - 1)), OUTBOX_RETRY_MAX)


async def _settle_failure(
    row: OutboxDocument, failure: Exception, opened: OpenJob | None
) -> OutboxOutcome:
    given_up = isinstance(failure, EffectGivenUpError) or row.attempts >= OUTBOX_MAX_ATTEMPTS
    error = (
        str(failure)
        if row.attempts > OUTBOX_MAX_ATTEMPTS
        else f"{type(failure).__name__}: {failure}"
    )
    retry_in = None if given_up else retry_delay(row.attempts)
    await outbox_repository.settle_failure(
        row.id, row.attempts, error[:OUTBOX_ERROR_MAX_CHARS], retry_in
    )
    if opened is not None:
        if retry_in is None:
            await opened.end(failure_of(failure))
        else:
            await opened.retry(failure, retry_in)
    fields = {
        "outbox_id": row.id,
        "effect": row.effect.value,
        "attempt": row.attempts,
        "error": error[:OUTBOX_ERROR_MAX_CHARS],
    }
    if given_up:
        log.error(f"{LogTag.WORKER} Outbox effect failed for good", **fields)
        outcome = OutboxOutcome.FAILED
    else:
        log.warning(f"{LogTag.WORKER} Outbox effect failed; retrying", **fields)
        outcome = OutboxOutcome.RETRIED
    OUTBOX_EFFECT_TOTAL.labels(row.effect.value, outcome.value).inc()
    return outcome
