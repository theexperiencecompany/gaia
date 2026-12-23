"""Reproduce the model's trace on the real endpoint and a real Redis: a 500 after the claim swallows the retry.

Run from the repo root with Redis at REDIS_URL:
  uv run --package gaia python verification/python-protocols/awaiting_founder/composio_webhook_dedupe/repro.py
Real: webhook_composio, its SET NX claim, routing, the connection handler. Stubbed at seams: the
signature check (not under test), the auth-config lookup (fails once, as a database blip would),
and spawn_logged_task (records that the expiry was handed off instead of running it).
"""

import asyncio
from collections.abc import Coroutine
import json
import os
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
from fastapi import HTTPException
from starlette.requests import Request
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.api.v1.endpoints import (
    webhook_composio as endpoint,
)
from app.config.oauth_config import (
    get_integration_by_toolkit,
)
from app.db.redis import redis_cache

EXPIRED_EVENT = {
    "id": "msg_repro",
    "type": "composio.connected_account.expired",
    "timestamp": "2026-12-18T10:00:00Z",
    "metadata": {"project_id": "proj_x", "org_id": "org_x"},
    "data": {
        "id": "ca_repro",
        "user_id": "507f1f77bcf86cd799439011",
        "status": "EXPIRED",
        "status_reason": "refresh_token_revoked",
        "is_disabled": False,
        "toolkit": {"slug": "NOTION"},
        "auth_config": {
            "id": "ac_repro",
            "auth_scheme": "OAUTH2",
            "is_composio_managed": True,
            "is_disabled": False,
        },
        "state": {"authScheme": "OAUTH2", "val": {"status": "EXPIRED"}},
        "data": {},
        "params": {},
        "created_at": "2026-05-02T09:12:44Z",
        "updated_at": "2026-12-18T10:00:00Z",
    },
}


def _delivery(webhook_id: str) -> Request:
    body = json.dumps(EXPIRED_EVENT).encode()

    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": body, "more_body": False}

    headers = [(b"content-type", b"application/json"), (b"webhook-id", webhook_id.encode())]
    return Request(
        {"type": "http", "method": "POST", "path": "/webhook/composio", "headers": headers}, receive
    )


async def main() -> None:
    print(f"Redis: {os.environ['REDIS_URL']}")
    await redis_cache.client.ping()
    webhook_id = f"msg_repro_{uuid.uuid4().hex[:8]}"
    lookup = AsyncMock(side_effect=[ConnectionError("database blip"), None])
    handed_off: list[str] = []

    def spawn(name: str, coroutine: Coroutine[object, object, object], **_: object) -> None:
        handed_off.append(name)
        coroutine.close()  # the repro only counts the hand-off

    with (
        patch.object(endpoint, "verify_composio_webhook_signature", AsyncMock()),
        patch.object(endpoint, "integration_for_auth_config", lookup),
        patch.object(endpoint, "get_integration_by_toolkit", get_integration_by_toolkit),
        patch.object(endpoint, "spawn_logged_task", spawn),
    ):
        try:
            first = await endpoint.webhook_composio(_delivery(webhook_id))
            print(f"delivery 1 -> 200 {first.message}")
        except (ConnectionError, HTTPException) as failed:
            print(f"delivery 1 -> 500 ({type(failed).__name__}: {failed}); Composio redelivers")
        second = await endpoint.webhook_composio(_delivery(webhook_id))
        print(f"delivery 2 -> 200 {second.message}")
    print(f"claim key TTL left: {await redis_cache.client.ttl(f'webhook:composio:{webhook_id}')}s")
    print(f"expiry handed off: {len(handed_off)} time(s)")
    if not handed_off and second.message == "Duplicate webhook ignored":
        print(
            "REPRODUCED: the retry of a delivery that failed after its claim was dropped as a duplicate"
        )
        sys.exit(1)
    print("not reproduced")


if __name__ == "__main__":
    asyncio.run(main())
