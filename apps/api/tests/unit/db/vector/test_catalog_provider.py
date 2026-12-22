"""The catalog store provider: returns the store at once and seeds every catalog into it beside."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from app.db.vector.catalog_provider import initialize_catalog_store
from app.db.vector.catalog_store import CatalogStore
from shared.py.wide_events import spawn_logged_task

_MOD = "app.db.vector.catalog_provider"


async def _load_store() -> CatalogStore:
    loader = cast(Callable[[], Awaitable[CatalogStore]], initialize_catalog_store().loader_func)
    return await loader()


async def test_the_store_is_ready_while_all_three_seeds_are_still_running() -> None:
    registry, store = object(), MagicMock()
    all_started, release, seeded = asyncio.Event(), asyncio.Event(), asyncio.Event()
    started: list[tuple[str, tuple[object, ...]]] = []

    def seed(name: str) -> Callable[..., Awaitable[None]]:
        async def run(*args: object) -> None:
            started.append((name, args))
            if len(started) == 3:
                all_started.set()
            await release.wait()
            seeded.set()

        return run

    with (
        patch(f"{_MOD}.CatalogStore", return_value=store),
        patch(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(f"{_MOD}.seed_tool_catalog", seed("tools")),
        patch(f"{_MOD}.seed_trigger_catalog", seed("triggers")),
        patch(f"{_MOD}.seed_knowledge_catalog", seed("knowledge")),
        patch(f"{_MOD}.spawn_logged_task", wraps=spawn_logged_task) as spawned,
    ):
        built = await asyncio.wait_for(_load_store(), timeout=5)
        await asyncio.wait_for(all_started.wait(), timeout=5)

        assert built is store
        assert spawned.call_args.args[0] == "catalog_seed"
        assert not seeded.is_set()
        assert started == [
            ("tools", (store, registry)),
            ("triggers", (store,)),
            ("knowledge", (store,)),
        ]
        release.set()
        await asyncio.wait_for(seeded.wait(), timeout=5)
