"""Bring up the app's providers for a suite that calls app code in-process."""

from __future__ import annotations

import asyncio

# Cases run concurrently under --concurrency; only one may do the first registration.
_lock = asyncio.Lock()
_registered = False


async def ensure_app_registered() -> None:
    """Register the lazy providers and verify Redis, once per process (Postgres opens lazily on first use).

    Imports are deferred: importing app.* at suite-registration time caches
    settings and providers from before the run's own environment is loaded.
    """
    global _registered
    async with _lock:
        if _registered:
            return
        from app.core.provider_registration import boot_process
        from app.db.redis import redis_cache

        boot_process("arq_worker")
        await redis_cache.verify_connection()
        _registered = True
