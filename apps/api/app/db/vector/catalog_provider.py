"""The lazy provider that builds the catalog store and seeds it beside the boot."""

import asyncio

from app.agents.tools.core.registry import ToolRegistry, get_tool_registry
from app.constants.catalog import CATALOG_STORE_PROVIDER
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
from app.db.vector.catalog_store import CatalogStore
from app.db.vector.knowledge_catalog import seed_knowledge_catalog
from app.db.vector.tool_catalog import seed_tool_catalog
from app.db.vector.trigger_catalog import seed_trigger_catalog
from shared.py.wide_events import spawn_logged_task


async def _seed(store: CatalogStore, registry: ToolRegistry) -> None:
    """Sync the builtin tools, subagent pointers, triggers and knowledge base, all at once."""
    await asyncio.gather(
        seed_tool_catalog(store, registry),
        seed_trigger_catalog(store),
        seed_knowledge_catalog(store),
    )


@lazy_provider(
    name=CATALOG_STORE_PROVIDER,
    required_keys=[],
    strategy=MissingKeyStrategy.ERROR,
    # Built at startup so the seed starts then. Replicas serialize on the seed lock.
    auto_initialize=True,
)
async def initialize_catalog_store() -> CatalogStore:
    """Create the catalog store and start its seed, which nothing waits for.

    A self-host's local model takes minutes over a fresh database; until a document is
    embedded the store finds it by its words.
    """
    store = CatalogStore()
    spawn_logged_task("catalog_seed", _seed(store, await get_tool_registry()))
    return store
