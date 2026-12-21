"""Plan entitlements: get_limits_for_plan, apps/api/app/config/rate_limits.py:406, over FEATURE_LIMITS.

Rules: only PRO gets the Pro allowance, every other plan gets Free's; and for every feature
Pro is never tighter than Free under the enforcer's reading (tiered_rate_limiter.py:221): day
and month both 0 is no access, otherwise a 0 period is uncapped.
Why: a plan that reads as Pro by mistake gives paid features away, and a Pro allowance below
Free's means upgrading takes something away from a paying user.
"""

from app.config.rate_limits import FEATURE_LIMITS, RateLimitConfig, get_limits_for_plan
from app.models.payment_models import PlanType

_FEATURES = tuple(sorted(FEATURE_LIMITS))


def _has_access(limits: RateLimitConfig) -> bool:
    return limits.day > 0 or limits.month > 0


def _covers(pro: int, free: int) -> bool:
    """Whether a Pro period cap allows at least what the Free one does (0 = uncapped)."""
    return pro == 0 or (free != 0 and pro >= free)


def pro_is_never_tighter_than_free(feature_index: int, plan: PlanType) -> None:
    """Check non-Pro plans read Free's limits, and Pro allows at least what Free does."""
    assert 0 <= feature_index < len(_FEATURES)
    feature = _FEATURES[feature_index]
    limits = get_limits_for_plan(feature, plan)
    free = get_limits_for_plan(feature, PlanType.FREE)
    pro = get_limits_for_plan(feature, PlanType.PRO)
    assert limits == (pro if plan is PlanType.PRO else free)
    if _has_access(free):
        assert _has_access(pro)
        assert _covers(pro.day, free.day)
        assert _covers(pro.month, free.month)
