"""cache_prune.py keeps active master caches and prunes superseded/stale entries."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from lib import cache_prune
from lib.cache_prune import ALERT_THRESHOLD_BYTES, DEFAULT_BRANCH_REF, GIB, CacheEntry

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


def _entry(
    cid: int,
    key: str,
    size_mb: int,
    *,
    ref: str = DEFAULT_BRANCH_REF,
    age_hours: int = 1,
) -> CacheEntry:
    ts = NOW - timedelta(hours=age_hours)
    return CacheEntry(
        id=cid,
        key=key,
        ref=ref,
        size_bytes=size_mb * 1024 * 1024,
        created_at=ts,
        last_accessed_at=ts,
    )


def test_keeps_only_newest_master_entry_for_large_cache_families() -> None:
    entries = [
        _entry(1, "fastembed-Linux-old1", 860, age_hours=48),
        _entry(2, "fastembed-Linux-old2", 860, age_hours=24),
        _entry(3, "fastembed-Linux-new", 860, age_hours=2),
        _entry(4, "nextjs-Linux-old", 700, age_hours=30),
        _entry(5, "nextjs-Linux-new", 720, age_hours=1),
        _entry(6, "setup-uv-2-old", 480, age_hours=72),
        _entry(7, "setup-uv-2-new", 490, age_hours=3),
    ]

    plan = cache_prune.plan_prune(entries, now=NOW)

    assert {e.id for e in plan.keep} == {3, 5, 7}
    assert {e.id for e in plan.delete} == {1, 2, 4, 6}
    assert plan.after_bytes < plan.before_bytes


def test_prunes_excess_high_churn_pr_caches_and_stale_branch_caches() -> None:
    entries = [
        _entry(i, f"react-doctor-scan-{i}", 2, ref=f"refs/pull/{i}/merge", age_hours=i)
        for i in range(1, 25)
    ]
    entries.append(_entry(100, "custom-old", 50, ref="refs/pull/99/merge", age_hours=30))
    entries.append(_entry(101, "custom-fresh", 50, ref="refs/pull/100/merge", age_hours=2))

    plan = cache_prune.plan_prune(entries, now=NOW)

    kept_ids = {e.id for e in plan.keep}
    assert (
        len([e for e in plan.keep if e.key.startswith("react-doctor-scan-")])
        == cache_prune.HIGH_CHURN_KEEP
    )
    assert 101 in kept_ids
    assert 100 not in kept_ids


def test_overflow_alert_reports_usage_and_top_remaining_families() -> None:
    entries = [
        _entry(1, "fastembed-Linux-new", 4500),
        _entry(2, "nextjs-Linux-new", 3800),
    ]
    plan = cache_prune.plan_prune(entries, now=NOW)

    assert plan.after_bytes >= ALERT_THRESHOLD_BYTES
    msg = cache_prune.overflow_alert_message(plan, deleted_count=4)
    assert "still high after auto-prune" in msg
    assert "fastembed" in msg
    assert "nextjs" in msg
    assert f"{plan.after_bytes / GIB:.2f} GB" in msg
