"""cache_prune.py — pure planning logic for pruning stale GitHub Actions caches.

GitHub enforces a hard 10 GB cache cap per repository. Once usage crosses 10 GB,
GitHub silently evicts active caches (uv, Next.js, fastembed, Chromium), slowing
every CI run by 2–4 minutes with no error. This module plans which superseded or
orphaned cache entries to delete so active usage stays well under the cap, and
formats a Slack alert only when usage remains above the warning threshold after
pruning.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import re

DEFAULT_BRANCH_REF = "refs/heads/master"
GIB = 1024**3
MIB = 1024**2
# Alert Slack only if total cache usage STILL exceeds 75% of GitHub's 10 GB cap after pruning.
ALERT_THRESHOLD_BYTES = int(7.5 * GIB)

# Non-master branch caches older than this are pruned (merged/closed PRs & old merge batches).
PR_CACHE_MAX_AGE = timedelta(hours=24)
# High-churn per-PR linter caches (e.g. react-doctor-scan-*): keep only the newest few.
HIGH_CHURN_KEEP = 15
HIGH_CHURN_PREFIXES = ("react-doctor-scan-", "e2e-timings-", "e2e-screen-timings-")

# Master cache families: keep the newest N entries on refs/heads/master and prune superseded ones.
FAMILY_KEEP_COUNTS: tuple[tuple[str, re.Pattern[str], int], ...] = (
    ("nextjs", re.compile(r"^nextjs-"), 1),
    ("fastembed", re.compile(r"^fastembed-"), 1),
    ("setup-uv", re.compile(r"^setup-uv-"), 1),
    ("chromium", re.compile(r"^(?:chromium-headless-shell|playwright)-"), 1),
    ("setup-go", re.compile(r"^setup-go-"), 1),
    ("buildkit", re.compile(r"^buildkit-blob-"), 2),
)


@dataclass(frozen=True)
class CacheEntry:
    """One GitHub Actions cache entry."""

    id: int
    key: str
    ref: str
    size_bytes: int
    created_at: datetime
    last_accessed_at: datetime


@dataclass(frozen=True)
class PrunePlan:
    """Which entries to delete, which stay, and the projected before/after footprint."""

    delete: tuple[CacheEntry, ...]
    keep: tuple[CacheEntry, ...]
    before_bytes: int
    after_bytes: int


def cache_family(key: str) -> str:
    """Map a raw cache key to its logical family name for deduplication and reporting."""
    for family, pattern, _keep in FAMILY_KEEP_COUNTS:
        if pattern.match(key):
            return family
    for prefix in HIGH_CHURN_PREFIXES:
        if key.startswith(prefix):
            return prefix.rstrip("-")
    parts = key.split("-")
    return "-".join(parts[:2]) if len(parts) >= 2 else key


def _family_keep_limit(key: str) -> int | None:
    for _family, pattern, keep in FAMILY_KEEP_COUNTS:
        if pattern.match(key):
            return keep
    return None


def _is_high_churn(key: str) -> bool:
    return any(key.startswith(prefix) for prefix in HIGH_CHURN_PREFIXES)


def plan_prune(entries: Sequence[CacheEntry], *, now: datetime | None = None) -> PrunePlan:
    """Choose stale/superseded cache entries to delete while preserving every active cache."""
    current = now or datetime.now(UTC)
    delete_ids: set[int] = set()

    # 1. Master big cache families: keep only the newest N per family (by created_at desc).
    by_family: dict[str, list[CacheEntry]] = defaultdict(list)
    high_churn: dict[str, list[CacheEntry]] = defaultdict(list)
    for entry in entries:
        if _is_high_churn(entry.key):
            high_churn[cache_family(entry.key)].append(entry)
            continue
        limit = _family_keep_limit(entry.key)
        if limit is not None:
            by_family[cache_family(entry.key)].append(entry)
            continue
        # Unknown non-master caches older than PR_CACHE_MAX_AGE are stale branch leftovers.
        if (
            entry.ref != DEFAULT_BRANCH_REF
            and (current - entry.last_accessed_at) > PR_CACHE_MAX_AGE
        ):
            delete_ids.add(entry.id)

    for family, group in by_family.items():
        limit = next(k for f, _p, k in FAMILY_KEEP_COUNTS if f == family)
        master_entries = sorted(
            (e for e in group if e.ref == DEFAULT_BRANCH_REF),
            key=lambda e: (e.created_at, e.id),
            reverse=True,
        )
        other_entries = sorted(
            (e for e in group if e.ref != DEFAULT_BRANCH_REF),
            key=lambda e: (e.created_at, e.id),
            reverse=True,
        )
        # Keep newest `limit` on master (or overall if master has none yet).
        kept = master_entries[:limit] if master_entries else other_entries[:limit]
        kept_ids = {e.id for e in kept}
        for entry in group:
            if entry.id not in kept_ids:
                delete_ids.add(entry.id)

    # 2. High-churn per-PR caches (react-doctor-scan, e2e-timings): keep newest HIGH_CHURN_KEEP.
    for group in high_churn.values():
        ordered = sorted(group, key=lambda e: (e.last_accessed_at, e.id), reverse=True)
        for entry in ordered[HIGH_CHURN_KEEP:]:
            delete_ids.add(entry.id)

    to_delete = tuple(
        sorted((e for e in entries if e.id in delete_ids), key=lambda e: e.size_bytes, reverse=True)
    )
    to_keep = tuple(e for e in entries if e.id not in delete_ids)
    before = sum(e.size_bytes for e in entries)
    after = sum(e.size_bytes for e in to_keep)
    return PrunePlan(delete=to_delete, keep=to_keep, before_bytes=before, after_bytes=after)


def top_consumers(entries: Sequence[CacheEntry], *, limit: int = 5) -> list[tuple[str, int, int]]:
    """Return top `(family, count, total_bytes)` sorted by bytes descending."""
    counts: dict[str, int] = defaultdict(int)
    sizes: dict[str, int] = defaultdict(int)
    for entry in entries:
        fam = cache_family(entry.key)
        counts[fam] += 1
        sizes[fam] += entry.size_bytes
    ranked = [(fam, counts[fam], sizes[fam]) for fam in sizes]
    ranked.sort(key=lambda item: item[2], reverse=True)
    return ranked[:limit]


def fmt_bytes(num_bytes: int) -> str:
    if num_bytes >= GIB:
        return f"{num_bytes / GIB:.2f} GB"
    return f"{num_bytes / MIB:.0f} MB"


def overflow_alert_message(plan: PrunePlan, *, deleted_count: int) -> str:
    """Format the Slack alert sent ONLY when cache stays above ALERT_THRESHOLD_BYTES after pruning."""
    lines = [
        "*GitHub Actions cache still high after auto-prune*",
        f"• Usage: {fmt_bytes(plan.after_bytes)} / 10.00 GB cap "
        f"(was {fmt_bytes(plan.before_bytes)}; pruned {deleted_count} stale entries)",
        "• Top remaining cache families:",
    ]
    for family, count, size in top_consumers(plan.keep):
        lines.append(f"    • {family}: {fmt_bytes(size)} ({count} entries)")
    return "\n".join(lines)
