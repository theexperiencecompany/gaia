"""The guessing lockout counts unknown slugs on two of the link routes, not on the others.

Run from the repo root, under `bash scripts/ci/test-services.sh exec --`:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/links_guessing_lockout/repro.py
Real: the short_links router (resolve, meta, content-token, download, pdf), abuse.record_miss over
a real Redis, get_link over a migrated Postgres, driven through an ASGI client from one address.
Only the rate limiter is off, so the per-route limits do not mask the lockout.
"""

import asyncio
from pathlib import Path
import secrets
import sys

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[4] / "apps" / "api"))
sys.path.insert(0, str(HERE.parents[2]))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

# isort: split
from fastapi import FastAPI
from harness.interleave import Scheduler
from harness.postgres import gated_postgres
import httpx

from app.api.v1.endpoints.short_links import router
from app.api.v1.middleware.rate_limiter import limiter
from app.constants.short_links import MAX_RESOLVE_MISSES
from app.core.exception_handlers import register_exception_handlers

LOOKUPS = MAX_RESOLVE_MISSES + 5
UNKNOWN_SLUG = "{:011d}"


async def misses_through(app: FastAPI, method: str, path: str) -> list[int]:
    """Request path (with {slug}) for LOOKUPS distinct unknown slugs from one fresh address; return the statuses."""
    address = f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.{secrets.randbelow(250)}"
    transport = httpx.ASGITransport(app=app, client=(address, 4000))
    statuses = []
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for n in range(LOOKUPS):
            slug = UNKNOWN_SLUG.format(n + secrets.randbelow(10**8) * 100)
            response = await client.request(method, path.format(slug=slug))
            statuses.append(response.status_code)
    return statuses


async def main() -> int:
    limiter.enabled = False
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router)
    prefix = router.prefix
    routes = {
        "resolve  GET  /{slug}": ("GET", prefix + "/{slug}"),
        "meta     GET  /{slug}/meta": ("GET", prefix + "/{slug}/meta"),
        "download GET  /{slug}/download": ("GET", prefix + "/{slug}/download"),
        "pdf      GET  /{slug}/pdf": ("GET", prefix + "/{slug}/pdf"),
        "token    POST /{slug}/content-token": ("POST", prefix + "/{slug}/content-token"),
    }
    unlocked = []
    async with gated_postgres(Scheduler()):
        for name, (method, path) in routes.items():
            statuses = await misses_through(app, method, path)
            locked = 429 in statuses
            print(
                f"{name:34} {LOOKUPS} unknown slugs -> locked out: {locked}  (statuses {sorted(set(statuses))})"
            )
            if not locked:
                unlocked.append(name.split()[0])
    print(f"routes that let one address guess without a lockout: {unlocked}")
    print(
        "REPRODUCED: the lockout is bypassed through" if unlocked else "not reproduced",
        unlocked or "",
    )
    return 0 if unlocked else 1


sys.exit(asyncio.run(main()))
