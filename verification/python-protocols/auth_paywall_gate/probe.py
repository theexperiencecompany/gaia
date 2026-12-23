"""The entitlement gate over every cached-plan and plan-read outcome: pass, 402, or 503 with Retry-After.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --` (a real Redis holds the plan cache):
  uv run --frozen --package gaia --group verification python verification/python-protocols/auth_paywall_gate/probe.py

Rules: auth.paywall_confirms_stale_free (a cached FREE is confirmed live before 402),
auth.paywall_outage_503 (an unreadable plan is 503 + Retry-After, never 402 or a free pass),
auth.anonymous_not_paywalled (no user: the request goes through untouched).
Real: EntitlementMiddleware, require_active_subscription, is_paid, get_cached_plan_type,
invalidate_plan_cache and a real Redis. Stubbed (the database seam): get_user_subscription_status, the
live plan read, which each case sets to PRO, FREE or an outage; the paywall:blocked analytics capture.
"""

import asyncio
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "apps" / "api"))
from fastapi import FastAPI, Request, Response
import httpx
from starlette.middleware.base import RequestResponseEndpoint
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.api.v1.middleware.entitlement import ENTITLEMENT_RETRY_AFTER_SECONDS, EntitlementMiddleware
from app.config.settings import settings
from app.constants.cache import SUBSCRIPTION_PLAN_CACHE_PREFIX, SUBSCRIPTION_PLAN_CACHE_TTL
from app.db.redis import redis_cache
from app.models.payment_models import PlanType, UserSubscriptionStatus
from app.models.user_models import AuthenticatedUser
from app.services.payments.payment_service import payment_service
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.ids import new_object_id

PAID_ONLY_PATH = "/api/v1/todos"
FREE_PATH = "/api/v1/user/me"


def build_app(user: AuthenticatedUser | None) -> FastAPI:
    app = FastAPI()
    app.add_middleware(EntitlementMiddleware)

    @app.middleware("http")
    async def sign_in(request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.user = user
        return await call_next(request)

    @app.get(PAID_ONLY_PATH)
    @app.get(FREE_PATH)
    async def ok() -> dict[str, bool]:
        return {"ok": True}

    return app


def status_of(plan: PlanType) -> UserSubscriptionStatus:
    return UserSubscriptionStatus(
        user_id="u", can_upgrade=True, can_downgrade=False, has_subscription=False, plan_type=plan
    )


async def case(
    name: str,
    cached: PlanType | None,
    live: PlanType | Exception | None,
    *,
    user: bool = True,
    path: str = PAID_ONLY_PATH,
) -> tuple[str, int, str | None, object]:
    """Run one request; return (name, status, retry_after, cache_after)."""
    user_id = new_object_id()
    key = f"{SUBSCRIPTION_PLAN_CACHE_PREFIX}{user_id}"
    if cached is not None:
        await redis_cache.set(key, {"plan_type": cached.value}, ttl=SUBSCRIPTION_PLAN_CACHE_TTL)
    auth_user = AuthenticatedUser(user_id=user_id) if user else None
    read = AsyncMock(
        side_effect=live if isinstance(live, Exception) else None,
        return_value=status_of(live) if isinstance(live, PlanType) else None,
    )
    with (
        patch.object(payment_service, "get_user_subscription_status", read),
        patch("app.decorators.entitlements.capture"),
    ):
        transport = httpx.ASGITransport(app=build_app(auth_user))
        # The API's auth middleware binds this for every request; the gate captures paywall:blocked under it.
        with analytics_context(worker_context(Trigger.SYSTEM)):
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
                response = await client.get(path)
    after = await redis_cache.get(key)
    return name, response.status_code, response.headers.get("retry-after"), after


EXPECT = {
    "cached PRO": (200, None),
    "stale cached FREE, live PRO": (200, None),
    "cached FREE, live FREE": (402, None),
    "no cache, live FREE": (402, None),
    "no cache, live read fails": (503, str(ENTITLEMENT_RETRY_AFTER_SECONDS)),
    "cached FREE, live confirm fails": (503, str(ENTITLEMENT_RETRY_AFTER_SECONDS)),
    "anonymous": (200, None),
    "free path, cached FREE, live FREE": (200, None),
}


async def main() -> int:
    assert settings.deployment.enforces_plans, "the gate runs only where plans are enforced"
    outage = RuntimeError("database unreachable")
    results = [
        await case("cached PRO", PlanType.PRO, outage),
        await case("stale cached FREE, live PRO", PlanType.FREE, PlanType.PRO),
        await case("cached FREE, live FREE", PlanType.FREE, PlanType.FREE),
        await case("no cache, live FREE", None, PlanType.FREE),
        await case("no cache, live read fails", None, outage),
        await case("cached FREE, live confirm fails", PlanType.FREE, outage),
        await case("anonymous", PlanType.FREE, outage, user=False),
        await case(
            "free path, cached FREE, live FREE", PlanType.FREE, PlanType.FREE, path=FREE_PATH
        ),
    ]
    failed = 0
    for name, status, retry_after, cache_after in results:
        want_status, want_retry = EXPECT[name]
        ok = status == want_status and retry_after == want_retry
        failed += not ok
        print(
            f"{'ok ' if ok else 'BAD'} {name:38} -> {status} retry-after={retry_after} cache_after={cache_after}"
        )
    print("HOLDS" if not failed else f"VIOLATED in {failed} case(s)")
    return 1 if failed else 0


sys.exit(asyncio.run(main()))
