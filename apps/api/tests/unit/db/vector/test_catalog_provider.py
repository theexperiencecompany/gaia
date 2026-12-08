"""The catalog store provider: builds the store, then seeds every catalog into it."""

from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.vector.catalog_provider import initialize_catalog_store
from app.db.vector.catalog_store import CatalogStore

_MOD = "app.db.vector.catalog_provider"


async def _load_store() -> CatalogStore:
    loader = cast(Callable[[], Awaitable[CatalogStore]], initialize_catalog_store().loader_func)
    return await loader()


async def test_the_store_is_seeded_with_tools_triggers_and_knowledge_in_that_order() -> None:
    calls: list[str] = []
    registry = object()
    store = MagicMock()

    async def _seed_tools(seeded_store: object, seeded_registry: object) -> None:
        assert (seeded_store, seeded_registry) == (store, registry)
        calls.append("tools")

    async def _seed_triggers(seeded_store: object) -> None:
        assert seeded_store is store
        calls.append("triggers")

    async def _seed_knowledge(seeded_store: object) -> None:
        assert seeded_store is store
        calls.append("knowledge")

    with (
        patch(f"{_MOD}.CatalogStore", return_value=store),
        patch(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry)),
        patch(f"{_MOD}.seed_tool_catalog", _seed_tools),
        patch(f"{_MOD}.seed_trigger_catalog", _seed_triggers),
        patch(f"{_MOD}.seed_knowledge_catalog", _seed_knowledge),
    ):
        built = await _load_store()

    assert built is store
    assert calls == ["tools", "triggers", "knowledge"]


async def test_a_failing_seed_stops_the_provider_instead_of_returning_a_half_seeded_store() -> None:
    with (
        patch(f"{_MOD}.CatalogStore", return_value=MagicMock()),
        patch(f"{_MOD}.get_tool_registry", AsyncMock(return_value=object())),
        patch(f"{_MOD}.seed_tool_catalog", AsyncMock(side_effect=RuntimeError("embed down"))),
        patch(f"{_MOD}.seed_trigger_catalog", AsyncMock()) as triggers,
        patch(f"{_MOD}.seed_knowledge_catalog", AsyncMock()) as knowledge,
    ):
        with pytest.raises(RuntimeError, match="embed down"):
            await _load_store()

    triggers.assert_not_awaited()
    knowledge.assert_not_awaited()
