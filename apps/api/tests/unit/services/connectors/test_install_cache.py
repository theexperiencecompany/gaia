"""E2B's install cache index: found by the install's hash, bounded, and never left pointing at nothing."""

import json
import time
from typing import Any

from e2b import AsyncSandbox, SandboxException
import pytest

from app.constants.connectors import (
    CONNECTOR_INSTALL_CACHE_KEY,
    CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS,
    CONNECTOR_INSTALL_CACHE_RETENTION_DAYS,
)
from app.db.redis import redis_cache
from app.services.connectors import install_cache
from app.services.sandbox.lifecycle import E2BAccess

_ACCESS = E2BAccess("e2b_test", "e2b.example")  # pragma: allowlist secret
_NOW = 1_800_000_000
_DAY = 86_400

pytestmark = pytest.mark.usefixtures("fake_redis")


@pytest.fixture
def deleted(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record every snapshot E2B is asked to delete, and freeze the clock."""
    calls: list[dict[str, Any]] = []

    async def delete(snapshot_id: str, **opts: Any) -> bool:
        calls.append({"snapshot_id": snapshot_id, **opts})
        return True

    monkeypatch.setattr(AsyncSandbox, "delete_snapshot", delete)
    monkeypatch.setattr(time, "time", lambda: float(_NOW))
    return calls


async def _index() -> dict[str, dict[str, Any]]:
    raw = await redis_cache.client.hgetall(CONNECTOR_INSTALL_CACHE_KEY)
    return {key: json.loads(value) for key, value in raw.items()}


async def _seed(key: str, used_at: int) -> None:
    entry = json.dumps({"snapshot_id": f"snap-{key}", "used_at": used_at})
    await redis_cache.client.hset(CONNECTOR_INSTALL_CACHE_KEY, mapping={key: entry})


def test_the_key_names_the_cluster_the_template_the_cpu_and_the_script() -> None:
    key = install_cache.snapshot_key("e2b.example", "base", "echo hi")

    assert key == install_cache.snapshot_key("e2b.example", "base", "echo hi")
    assert (
        len(
            {
                key,
                install_cache.snapshot_key("other.example", "base", "echo hi"),
                install_cache.snapshot_key(None, "base", "echo hi"),
                install_cache.snapshot_key("e2b.example", "gaia-connector", "echo hi"),
                install_cache.snapshot_key("e2b.example", "base", "echo bye"),
            }
        )
        == 5
    )
    assert "amd64" in install_cache._E2B_ARCH


async def test_a_stored_snapshot_is_found_by_its_key_and_only_its_key(
    deleted: list[dict[str, Any]],
) -> None:
    await install_cache.store("k1", "snap-1", _ACCESS)

    assert await install_cache.lookup("k1") == "snap-1"
    assert await install_cache.lookup("k2") is None
    assert await _index() == {"k1": {"snapshot_id": "snap-1", "used_at": _NOW}}
    assert deleted == []


@pytest.mark.parametrize(
    "raw", ["not json", "[]", '{"snapshot_id": 7, "used_at": 1}', '{"snapshot_id": "s"}']
)
async def test_an_entry_this_module_did_not_write_is_dropped_and_reads_as_a_miss(raw: str) -> None:
    await redis_cache.client.hset(CONNECTOR_INSTALL_CACHE_KEY, mapping={"k1": raw})

    assert await install_cache.lookup("k1") is None
    assert await _index() == {}


async def test_a_use_moves_the_snapshot_to_the_back_of_the_eviction_line(
    deleted: list[dict[str, Any]],
) -> None:
    await _seed("k1", _NOW - 5 * _DAY)

    await install_cache.touch("k1", "snap-k1")

    assert await _index() == {"k1": {"snapshot_id": "snap-k1", "used_at": _NOW}}


async def test_the_second_of_two_concurrent_installs_deletes_its_own_snapshot_and_gets_the_first(
    deleted: list[dict[str, Any]],
) -> None:
    first = await install_cache.store("k1", "snap-first", _ACCESS)
    second = await install_cache.store("k1", "snap-second", _ACCESS)

    assert (first, second) == ("snap-first", "snap-first")
    assert await install_cache.lookup("k1") == "snap-first"
    assert deleted == [
        {"snapshot_id": "snap-second", "api_key": _ACCESS.api_key, "domain": _ACCESS.domain}
    ]


async def test_a_snapshot_unused_for_the_retention_window_is_deleted_at_the_next_store(
    deleted: list[dict[str, Any]],
) -> None:
    window = CONNECTOR_INSTALL_CACHE_RETENTION_DAYS * _DAY
    await _seed("stale", _NOW - window - 1)
    await _seed("edge", _NOW - window)

    await install_cache.store("new", "snap-new", _ACCESS)

    assert CONNECTOR_INSTALL_CACHE_RETENTION_DAYS == 30
    assert [call["snapshot_id"] for call in deleted] == ["snap-stale"]
    assert sorted(await _index()) == ["edge", "new"]


async def test_past_the_cap_the_least_recently_used_snapshots_go_first(
    deleted: list[dict[str, Any]],
) -> None:
    for age in range(CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS + 1):
        await _seed(f"k{age}", _NOW - age - 1)

    await install_cache.store("new", "snap-new", _ACCESS)

    oldest = CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS
    assert CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS == 200
    assert [call["snapshot_id"] for call in deleted] == [f"snap-k{oldest}", f"snap-k{oldest - 1}"]
    index = await _index()
    assert len(index) == CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS
    assert "new" in index and "k0" in index


async def test_a_full_cache_at_exactly_the_cap_evicts_nothing(
    deleted: list[dict[str, Any]],
) -> None:
    for age in range(CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS - 1):
        await _seed(f"k{age}", _NOW - age - 1)

    await install_cache.store("new", "snap-new", _ACCESS)

    assert deleted == []
    assert len(await _index()) == CONNECTOR_INSTALL_CACHE_MAX_SNAPSHOTS


async def test_a_snapshot_e2b_refuses_to_delete_stays_indexed_for_the_next_eviction(
    deleted: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def refuse(snapshot_id: str, **_: Any) -> bool:
        raise SandboxException("502 from the cluster")

    monkeypatch.setattr(AsyncSandbox, "delete_snapshot", refuse)
    await _seed("stale", 0)

    await install_cache.store("new", "snap-new", _ACCESS)

    assert sorted(await _index()) == ["new", "stale"]


async def test_dropping_an_unusable_snapshot_forgets_it_and_deletes_what_e2b_holds(
    deleted: list[dict[str, Any]],
) -> None:
    await _seed("k1", _NOW)
    await _seed("k2", _NOW)

    await install_cache.drop("k1", "snap-k1", _ACCESS)

    assert sorted(await _index()) == ["k2"]
    assert [call["snapshot_id"] for call in deleted] == ["snap-k1"]


async def test_a_loser_whose_winner_vanished_meanwhile_indexes_its_own_snapshot(
    deleted: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    await install_cache.store("k1", "snap-first", _ACCESS)
    real_lookup = install_cache.lookup

    async def winner_dropped(key: str) -> str | None:
        await install_cache.drop(key, "snap-first", _ACCESS)
        return await real_lookup(key)

    monkeypatch.setattr(install_cache, "lookup", winner_dropped)

    kept = await install_cache.store("k1", "snap-second", _ACCESS)

    monkeypatch.setattr(install_cache, "lookup", real_lookup)
    assert kept == "snap-second"
    assert await install_cache.lookup("k1") == "snap-second"
    assert [d["snapshot_id"] for d in deleted] == ["snap-first"]
