"""The one analytics event a usage wall records when it refuses a request.

capture_limit_hit is called once per refusal by every wall (the tiered rate
limiter, the cost-budget gate, the mid-run budget stop, the bot burst limit).
"""

from enum import StrEnum

from app.models.payment_models import PlanType
from app.services.analytics_service import capture
from shared.py.analytics import AnalyticsId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.billing import LimitWindow, RateLimitHit
from shared.py.analytics.context import current_analytics_context


class LimitHitOrigin(StrEnum):
    """Who ran into the wall: the user directly, or a background run."""

    INTERACTIVE = "interactive"
    BACKGROUND = "background"


def current_limit_origin() -> LimitHitOrigin:
    """Whether the work running right now was started by the user or by GAIA."""
    if current_analytics_context().attribution.trigger is Trigger.INTERACTIVE:
        return LimitHitOrigin.INTERACTIVE
    return LimitHitOrigin.BACKGROUND


def capture_limit_hit(
    analytics_id: AnalyticsId,
    feature_key: str,
    plan: PlanType | None,
    *,
    origin: LimitHitOrigin | None = None,
    window: LimitWindow | None = None,
) -> None:
    """Record one refusal by a usage wall, after the wall has decided to refuse."""
    capture(
        analytics_id,
        RateLimitHit(
            feature=feature_key,
            plan=plan.value if plan else None,
            origin=origin.value if origin else None,
            window=window,
        ),
    )
