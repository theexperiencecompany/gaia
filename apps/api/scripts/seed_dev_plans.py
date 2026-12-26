"""Fill an empty plan catalogue, which the API refuses to boot without.

The catalogue scripts/payment_setup.py writes, priced as advertised instead of read from Dodo, for
a development database with no Dodo account behind it. A catalogue that has plans is left alone.
"""

import asyncio
import json

from app.db.postgresql import run_with_postgres
from app.db.repositories.plans import plan_repository
from scripts.plan_catalogue import ADVERTISED_PRO_MONTHLY_PRICE, ProductPrice, build_plan_catalogue


async def seed() -> int:
    """Create the plans if there are none; return how many there are."""
    if await plan_repository.count() == 0:
        advertised = json.loads(ADVERTISED_PRO_MONTHLY_PRICE.read_text())
        monthly = ProductPrice("dev_pro_monthly", advertised["amount"], advertised["currency"])
        yearly = ProductPrice("dev_pro_yearly", advertised["amount"] * 12, advertised["currency"])
        for plan in build_plan_catalogue(monthly, yearly):
            await plan_repository.create(plan)
    return await plan_repository.count()


if __name__ == "__main__":
    print(f"subscription_plans={asyncio.run(run_with_postgres(seed()))}")
