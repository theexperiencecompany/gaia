"""Daily activity for the usage heatmap, aggregated from the llm_calls ledger.

Each day's count is the user's distinct charged requests on that day of their
own calendar, so the year contribution grid and the percentile badge are backed
by durable Postgres data, not the short-lived Redis rate-limit counters. The
cross-user percentile compares UTC days, the one calendar every user shares.
"""

from datetime import UTC, date, datetime, timedelta
import json
from typing import NamedTuple, TypedDict, cast

from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
from app.db.repositories.llm_calls import llm_calls_repository
from app.db.repositories.users import user_repository
from app.models.user_models import UserDocument
from app.schemas.usage import ActivityDay, BadgeTier, UsageActivityResponse
from app.services.email import can_email_users, send_badge_earned_email
from app.utils.timezone import Timezone
from shared.py.wide_events import log

_THRESHOLDS_KEY = "usage:activity_pct_thresholds"
_THRESHOLDS_TTL = 86_400  # recompute the cross-user distribution at most daily
_PERCENTILE_WINDOW_DAYS = 30

# Badge tiers, weakest → strongest. Order doubles as the promotion ranking:
# a user is only ever "promoted" to a tier later in this tuple.
TIER_KEYS: tuple[BadgeTier, ...] = ("bronze", "silver", "gold", "diamond")


class ActivityTierStats(TypedDict):
    scanned: int
    promoted: int
    emailed: int


class _TierMeta(NamedTuple):
    threshold_key: str  # key into the cached thresholds dict
    percentile: float  # value the API reports for the earned tier
    top_label: str  # user-facing "top X%" wording


_TIER_META: dict[BadgeTier, _TierMeta] = {
    "diamond": _TierMeta("p999", 99.9, "0.1%"),
    "gold": _TierMeta("p99", 99.0, "1%"),
    "silver": _TierMeta("p90", 90.0, "10%"),
    "bronze": _TierMeta("p75", 75.0, "25%"),
}


def _tier_for_total(total: int, thresholds: dict[str, float]) -> BadgeTier | None:
    """Return the strongest tier a 30-day total qualifies for, or None."""
    for tier in reversed(TIER_KEYS):
        if total >= thresholds[_TIER_META[tier].threshold_key]:
            return tier
    return None


def _current_streak(counts: dict[date, int], today: date) -> int:
    """Return consecutive active days ending today.

    A long run that ended months ago must show 0, not its historical length.
    Today not being active yet doesn't break the run — count from yesterday.
    """
    cursor = today
    if counts.get(cursor, 0) <= 0:
        cursor -= timedelta(days=1)
    streak = 0
    while counts.get(cursor, 0) > 0:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


async def get_activity(user_id: str, days: int, zone: Timezone) -> UsageActivityResponse:
    """Trailing days, on the user's calendar in zone, of daily counts and tokens, plus streak, percentile, and tier."""
    end = zone.now().date()
    start = end - timedelta(days=days - 1)

    # Raw USD never goes to the client (see get_budget_status); tokens do, since
    # they're a capability number, not COGS.
    rows = await llm_calls_repository.daily_usage_since(user_id, start, zone)
    by_day = {row.date: row for row in rows}
    counts = {date: row.count for date, row in by_day.items()}

    day_list: list[ActivityDay] = []
    total = 0
    total_tokens = 0
    cursor = start
    while cursor <= end:
        key = cursor
        row = by_day.get(key)
        c = row.count if row else 0
        tokens = (row.input_tokens + row.output_tokens) if row else 0
        total += c
        total_tokens += tokens
        day_list.append(
            ActivityDay(
                date=key,
                count=c,
                tokens=tokens,
                input_tokens=row.input_tokens if row else 0,
                output_tokens=row.output_tokens if row else 0,
                cached_tokens=row.cached_tokens if row else 0,
                reasoning_tokens=row.reasoning_tokens if row else 0,
            )
        )
        cursor += timedelta(days=1)

    # Reuse the already-loaded window for the percentile total instead of a second
    # find, valid only when it is in UTC days, as the cross-user thresholds are, and
    # covers the trailing 30 days. Otherwise _percentile_tier reads it itself.
    window_start = _percentile_window_start()
    mine = (
        sum(c for d, c in counts.items() if d >= window_start)
        if zone.is_utc and start <= window_start
        else None
    )
    percentile, tier = await _percentile_tier(user_id, window_start, mine)
    return UsageActivityResponse(
        days=day_list,
        total=total,
        total_tokens=total_tokens,
        streak=_current_streak(counts, end),
        percentile=percentile,
        tier=tier,
    )


def _percentile_window_start() -> date:
    """First UTC day (inclusive) of the cross-user percentile comparison window.

    The query matches this boundary with an inclusive >=, so the window spans
    exactly _PERCENTILE_WINDOW_DAYS calendar days (today plus the prior
    _PERCENTILE_WINDOW_DAYS - 1) — subtracting the full count would include
    one extra day.
    """
    return (datetime.now(UTC) - timedelta(days=_PERCENTILE_WINDOW_DAYS - 1)).date()


async def _percentile_tier(
    user_id: str, window_start: date, mine: int | None
) -> tuple[float | None, BadgeTier | None]:
    """Return the user's activity percentile vs all users, and the badge tier it earns.

    Compares the user's 30-day total against cross-user thresholds recomputed
    at most once a day (cached in Redis). mine is that total when the caller
    already has the window's rows loaded; pass None and it's read here.
    """
    if mine is None:
        mine = sum(
            row.count
            for row in await llm_calls_repository.daily_usage_since(
                user_id, window_start, Timezone.utc()
            )
        )
    if mine <= 0:
        return None, None

    thresholds = await _percentile_thresholds(window_start)
    if not thresholds:
        return None, None
    tier = _tier_for_total(mine, thresholds)
    if tier is None:
        return None, None
    return _TIER_META[tier].percentile, tier


# RANK-based cutoffs: tier means "top X% of USERS", not "total clears a value
# quantile" — value quantiles break under heavy skew (one whale stretches p99
# past everyone, ranking the #2 most active user of hundreds below gold).
_TIER_RANK_FRACTIONS: dict[str, float] = {
    "p999": 0.001,
    "p99": 0.01,
    "p90": 0.10,
    "p75": 0.25,
}


async def _percentile_thresholds(window_start: date) -> dict[str, float]:
    client = redis_cache.redis
    if client is not None:
        cached = await client.get(_THRESHOLDS_KEY)
        if cached:
            return cast(dict[str, float], json.loads(cached))

    thresholds = await llm_calls_repository.rank_thresholds(window_start, _TIER_RANK_FRACTIONS)
    if thresholds and client is not None:
        await client.setex(_THRESHOLDS_KEY, _THRESHOLDS_TTL, json.dumps(thresholds))
    return thresholds


async def _record_tier(user_id: str, tier: BadgeTier) -> UserDocument | None:
    """Persist tier as the user's highest reached; return the doc only on first promotion.

    The guard is monotonic — a stored tier is only ever replaced by a stronger
    one — so downgrades are silent and the filtered update also serves as the
    idempotency lock for retried jobs.
    """
    lower_tiers: list[str] = list(TIER_KEYS[: TIER_KEYS.index(tier)])
    return await user_repository.record_activity_tier_promotion(user_id, tier, lower_tiers)


async def sync_activity_tiers(send_emails: bool = True) -> ActivityTierStats:
    """Recompute every active user's badge tier and record first-time promotions.

    With send_emails, each first-time promotion is recorded BEFORE its
    congratulations email is sent, so a failed send is at most a lost email,
    never a duplicate. send_emails=False seeds tiers silently for the
    deploy-day backfill, so existing standing doesn't trigger a mass blast.
    """
    window_start = _percentile_window_start()
    thresholds = await _percentile_thresholds(window_start)
    stats: ActivityTierStats = {"scanned": 0, "promoted": 0, "emailed": 0}
    if not thresholds:
        return stats

    send_emails = send_emails and await can_email_users()
    for user_id, total in await llm_calls_repository.user_window_totals(window_start):
        stats["scanned"] += 1
        tier = _tier_for_total(total, thresholds)
        if tier is None:
            continue
        user = await _record_tier(user_id, tier)
        if user is None:
            continue
        stats["promoted"] += 1
        if not send_emails or user.deletion is not None:
            continue
        try:
            stats["emailed"] += await send_badge_earned_email(
                user_email=user.email,
                user_name=user.name,
                user_id=user.id,
                tier=tier,
                top_label=_TIER_META[tier].top_label,
            )
        except Exception as e:
            # One bounced address must not abort the whole sweep; the tier is
            # already recorded, so this user simply misses the (nice-to-have)
            # email rather than risking a duplicate on retry.
            log.error(
                f"{LogTag.MAIL} badge email failed",
                user={"id": user.id},
                tier=tier,
                error=str(e),
                error_type=type(e).__name__,
            )
    return stats
