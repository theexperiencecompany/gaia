"""Regression: the server-URL dedup backfill must finish when a custom integration has no usable URL.

A connector (no mcp_config) or a loser of a contested key stays keyless, so a
loop that re-queries "keyless rows" until none are left never ended, and the
API hung at startup inside index creation.
"""

import asyncio
from typing import Any
from unittest.mock import patch

import pytest

from app.db.mongodb.indexes import _backfill_custom_server_url_keys


class _Cursor:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self._docs = docs

    def sort(self, *_: object) -> "_Cursor":
        return self

    async def to_list(self, length: int) -> list[dict[str, Any]]:
        await asyncio.sleep(0)  # a real driver yields here, which lets the timeout fire
        return self._docs[:length]


class _Integrations:
    """Keyless custom rows in _id order: a connector, an MCP server, and one whose key another row claims."""

    def __init__(self, keys_claimed: bool = False) -> None:
        self.keyless: list[dict[str, Any]] = [
            {"_id": 1, "integration_id": "conn-1", "created_by": "u1"},
            {
                "_id": 2,
                "integration_id": "mcp-2",
                "created_by": "u1",
                "mcp_config": {"server_url": "https://a.example/mcp"},
            },
            {
                "_id": 3,
                "integration_id": "mcp-3",
                "created_by": "u1",
                "mcp_config": {"server_url": "https://b.example/mcp"},
            },
        ]
        self._keys_claimed = keys_claimed
        self.queries: list[dict[str, Any]] = []
        self.updates: list[str] = []

    def find(self, query: dict[str, Any], *_: object) -> _Cursor:
        self.queries.append(query)
        after = query.get("_id", {}).get("$gt", 0)
        return _Cursor([d for d in self.keyless if d["_id"] > after])

    async def find_one(self, *_: object) -> dict[str, str] | None:
        return {"_id": "the-winner"} if self._keys_claimed else None

    async def update_one(self, query: dict[str, str], _: object) -> None:
        self.updates.append(query["integration_id"])


async def _run(collection: _Integrations, batch_size: int) -> None:
    with (
        patch("app.db.mongodb.indexes.get_async_collection", return_value=collection),
        patch("app.db.mongodb.indexes.SERVER_URL_BACKFILL_BATCH_SIZE", batch_size),
        patch("app.db.mongodb.indexes.log"),
    ):
        await asyncio.wait_for(_backfill_custom_server_url_keys(), timeout=2)


@pytest.mark.regression
async def test_the_backfill_finishes_when_rows_stay_keyless() -> None:
    collection = _Integrations(keys_claimed=True)

    await _run(collection, batch_size=1)

    assert collection.updates == []


async def test_the_backfill_walks_the_collection_in_id_batches_and_keys_every_row_once() -> None:
    collection = _Integrations()

    await _run(collection, batch_size=1)

    assert collection.updates == ["mcp-2", "mcp-3"]
    assert [q.get("_id") for q in collection.queries] == [
        None,
        {"$gt": 1},
        {"$gt": 2},
        {"$gt": 3},
    ]
