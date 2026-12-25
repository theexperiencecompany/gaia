"""The hourly run that erases every account past its date, one at a time.

An account is claimed before it is touched, which is what a restore checks: once a claim commits
the account can no longer come back. A failed account keeps its row and its error and is taken
again by the next run, until every store is empty.
"""

import asyncio
from collections import Counter
from time import monotonic

from app.constants.account_deletion import (
    ERASE_ALERT_ATTEMPTS,
    ERASE_BATCH_SIZE,
    ERASE_ERROR_MAX_CHARS,
    ERASE_LEASE,
    ERASE_RETRY_DELAY,
    ERASE_RUN_BUDGET,
    ERASE_TIMEOUT,
)
from app.constants.log_tags import LogTag
from app.db.repositories.account_deletions import account_deletion_repository
from app.db.repositories.users import user_repository
from app.models.account_deletion_models import AccountDeletionDocument
from app.services.account_deletion.erase import erase_account
from app.services.account_deletion.metrics import ACCOUNT_ERASURE_TOTAL, ErasureOutcome
from shared.py.wide_events import log


async def erase_due_accounts() -> Counter[ErasureOutcome]:
    """Erase the accounts past their date, longest-due first, and return how each run on one ended."""
    outcomes: Counter[ErasureOutcome] = Counter()
    started = monotonic()
    for _ in range(ERASE_BATCH_SIZE):
        if monotonic() - started >= ERASE_RUN_BUDGET.total_seconds():
            break
        claimed = await account_deletion_repository.claim_due(ERASE_LEASE)
        if claimed is None:
            break
        outcome = await _erase(claimed)
        ACCOUNT_ERASURE_TOTAL.labels(outcome.value).inc()
        outcomes[outcome] += 1
    return outcomes


async def _erase(claimed: AccountDeletionDocument) -> ErasureOutcome:
    failure: Exception | None = None
    try:
        user = await user_repository.get(claimed.user_id)
        if user is not None:
            async with asyncio.timeout(ERASE_TIMEOUT.total_seconds()):
                await erase_account(user)
    except Exception as error:  # kept on the row and retried; the next account must still go
        failure = error
    if failure is not None:
        return await _settle_failure(claimed, failure)
    log.audit("account erased", actor=claimed.user_id, attempt=claimed.attempts)
    return ErasureOutcome.ERASED


async def _settle_failure(claimed: AccountDeletionDocument, error: Exception) -> ErasureOutcome:
    reason = f"{type(error).__name__}: {error}"[:ERASE_ERROR_MAX_CHARS]
    await account_deletion_repository.record_failure(
        claimed.user_id, claimed.attempts, reason, ERASE_RETRY_DELAY
    )
    fields = {"user": {"id": claimed.user_id}, "attempt": claimed.attempts, "error": reason}
    if claimed.attempts >= ERASE_ALERT_ATTEMPTS:
        log.error(f"{LogTag.WORKER} Account erasure keeps failing", **fields)
        return ErasureOutcome.STUCK
    log.warning(f"{LogTag.WORKER} Account erasure failed; retrying next run", **fields)
    return ErasureOutcome.RETRYING
