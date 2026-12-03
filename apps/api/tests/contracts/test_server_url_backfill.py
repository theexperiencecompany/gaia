"""The custom-integration server-URL backfill against real Mongo."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import uuid

from motor.motor_asyncio import AsyncIOMotorCollection
import pytest

from app.db.mongodb.indexes import _backfill_custom_server_url_keys

# Long enough for a real pass on a few rows; a backfill that loops never finishes.
_BACKFILL_DEADLINE_SECONDS = 10


def _custom_row(owner: str, created_at: datetime, server_url: str | None) -> dict[str, object]:
    mcp_config: dict[str, object] = {} if server_url is None else {"server_url": server_url}
    return {
        "integration_id": f"bf-{uuid.uuid4().hex}",
        "source": "custom",
        "created_by": owner,
        "created_at": created_at,
        "mcp_config": mcp_config,
    }


async def test_backfill_ends_when_rows_stay_keyless(
    raw_collection: AsyncIOMotorCollection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.db.mongodb.indexes.get_async_collection", lambda _name: raw_collection)
    owner = f"owner-{uuid.uuid4().hex}"
    start = datetime(2026, 1, 1, tzinfo=UTC)
    winner, loser, no_url = (
        _custom_row(owner, start, "https://host/mcp"),
        _custom_row(owner, start + timedelta(minutes=1), "https://host/mcp/"),
        _custom_row(owner, start + timedelta(minutes=2), None),
    )
    await raw_collection.insert_many([winner, loser, no_url])

    await asyncio.wait_for(_backfill_custom_server_url_keys(), _BACKFILL_DEADLINE_SECONDS)

    keys = {
        doc["integration_id"]: doc.get("mcp_config", {}).get("server_url_normalized")
        async for doc in raw_collection.find({"created_by": owner})
    }
    assert keys[winner["integration_id"]] == "https://host/mcp"
    assert keys[loser["integration_id"]] is None
    assert keys[no_url["integration_id"]] is None
