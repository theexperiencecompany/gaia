#!/usr/bin/env python3
"""Grant or revoke dev Pro access for a local user, without the Dodo webhook flow.

Granting runs the dev seed's own Pro grant (dev_service.seed_dev_data with pro), the
same write POST /api/v1/dev/seed makes, so there is one way to mint a dev subscription.
Revoking marks that dev subscription cancelled. Either way the cached plan tier is dropped.

Usage (from apps/api/):
    python scripts/grant_pro_access.py --email user@example.com
    python scripts/grant_pro_access.py --email user@example.com --remove
"""

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path
import sys

# Allow `from app.*` imports when running the script directly
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.constants.payments import DEV_SUBSCRIPTION_PREFIX
from app.db.postgresql import close_postgresql_db, init_postgresql_engine
from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.payment_models import SubscriptionStatus, SubscriptionUpdate
from app.schemas.dev_schemas import SeedDevDataRequest
from app.services.dev_service import seed_dev_data
from app.services.payments.plan_cache import invalidate_plan_cache


async def grant_pro(email: str) -> None:
    """Give the user an active dev subscription unless one is already active."""
    result = await seed_dev_data(SeedDevDataRequest(email=email, pro=True))
    print(f"Done. '{email}' (id={result.user_id}) has Pro access.")


async def revoke_pro(email: str) -> None:
    """Cancel the user's dev subscription, leaving a real one alone."""
    user = await user_repository.get_by_email(email)
    if user is None:
        print(f"Error: no user found with email '{email}'")
        return
    revoked = await subscription_repository.apply_update_by_dodo_id(
        f"{DEV_SUBSCRIPTION_PREFIX}{user.id}",
        SubscriptionUpdate(status=SubscriptionStatus.CANCELLED.value),
        if_not_newer_than=datetime.now(UTC),
    )
    if not revoked:
        print("No dev subscription found for this user. Nothing to remove.")
        return
    await invalidate_plan_cache(user.id)
    print(f"Done. Pro access revoked for '{email}'.")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Grant or revoke dev Pro access for a GAIA user")
    parser.add_argument("--email", required=True, help="User email address")
    parser.add_argument(
        "--remove", action="store_true", help="Revoke Pro access instead of granting it"
    )
    args = parser.parse_args()

    init_postgresql_engine()
    try:
        await (revoke_pro(args.email) if args.remove else grant_pro(args.email))
    finally:
        await close_postgresql_db()


if __name__ == "__main__":
    asyncio.run(main())
