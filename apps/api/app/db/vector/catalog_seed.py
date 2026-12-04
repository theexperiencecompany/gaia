"""Reconcile part of the catalog with its source of truth, once across replicas.

Seeding is enrichment that must never abort boot: when the embedder is
unreachable the catalog is left as it was, loudly, and the next boot or the next
index call recomputes the diff from the table and retries. Any other failure
(the database, a bad document) raises.
"""

from collections.abc import Callable, Collection, Sequence

from google.genai.errors import APIError
from langchain_google_genai._common import GoogleGenerativeAIError
from langgraph.store.base import PutOp

from app.constants.catalog import (
    CATALOG_SEED_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    CATALOG_SEED_LOCK_KEY_PREFIX,
    CATALOG_SEED_LOCK_LEASE_SECONDS,
    CATALOG_SEED_LOCK_MAX_HOLD_SECONDS,
    CATALOG_SEED_LOCK_RENEW_SECONDS,
)
from app.constants.log_tags import LogTag
from app.db.vector.catalog_store import CatalogStore, DocKey
from app.embeddings.engine import FAIL_FAST_ERRORS
from app.utils.redis_lock import DistributedLock
from shared.py.retry import is_retryable_status
from shared.py.wide_events import log


def _embedder_unreachable(exc: Exception) -> bool:
    """Whether exc is the embedder being down rather than refusing: the hosted embedder's fail-fast errors, or Gemini's wrapper around a network failure or a retryable status."""
    if isinstance(exc, FAIL_FAST_ERRORS):
        return True
    if not isinstance(exc, GoogleGenerativeAIError):
        return False
    cause = exc.__cause__
    return not isinstance(cause, APIError) or is_retryable_status(cause.code)


def _seed_lock(name: str) -> DistributedLock:
    return DistributedLock(
        f"{CATALOG_SEED_LOCK_KEY_PREFIX}{name}",
        lease_seconds=CATALOG_SEED_LOCK_LEASE_SECONDS,
        acquire_timeout_seconds=CATALOG_SEED_LOCK_ACQUIRE_TIMEOUT_SECONDS,
        renew_seconds=CATALOG_SEED_LOCK_RENEW_SECONDS,
        max_hold_seconds=CATALOG_SEED_LOCK_MAX_HOLD_SECONDS,
    )


async def seed_catalog(
    store: CatalogStore,
    desired: Sequence[PutOp],
    *,
    namespaces: Collection[str],
    lock_name: str,
    keep: Callable[[DocKey], bool] = lambda _: False,
) -> None:
    """Sync the namespaces to desired under a cross-replica lock named lock_name.

    The diff is read inside the lease, so a replica that waited out a leader's
    seed finds nothing left to embed.
    """

    async def sync() -> None:
        try:
            result = await store.sync(desired, namespaces=namespaces, keep=keep)
        except Exception as exc:
            if not _embedder_unreachable(exc):
                raise
            log.error(
                f"{LogTag.VECTOR} catalog seed could not embed; leaving it for the next retry",
                lock_name=lock_name,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            return
        log.info(
            f"{LogTag.VECTOR} catalog seed done",
            lock_name=lock_name,
            upserted=result.upserted,
            deleted=result.deleted,
        )

    await _seed_lock(lock_name).run_idempotent(sync)
