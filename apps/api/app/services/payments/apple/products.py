"""What GAIA sells in the App Store."""

from typing import Final

from app.config.settings import settings
from app.models.payment_models import PlanDuration

#: The product of each billing cycle; the ids are set in App Store Connect for good.
APPLE_PRODUCT_IDS: Final[dict[PlanDuration, str]] = {
    PlanDuration.MONTHLY: "io.heygaia.gaiamobile.pro.monthly",
    PlanDuration.YEARLY: "io.heygaia.gaiamobile.pro.yearly",
}
APPLE_PLAN_OF_PRODUCT: Final[dict[str | None, PlanDuration]] = {
    product: cycle for cycle, product in APPLE_PRODUCT_IDS.items()
}


def is_sold_through_apple() -> bool:
    """Whether this deployment sells Pro in the App Store; development sells the local test store's."""
    return settings.deployment.enforces_plans and settings.APPLE_APP_ID is not None
