"""The lazy provider that builds the catalog store and seeds it at boot."""

from app.agents.tools.core.registry import get_tool_registry
from app.constants.catalog import CATALOG_STORE_PROVIDER
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider
from app.db.vector.catalog_store import CatalogStore
from app.db.vector.knowledge_catalog import seed_knowledge_catalog
from app.db.vector.tool_catalog import seed_tool_catalog
from app.db.vector.trigger_catalog import seed_trigger_catalog


@lazy_provider(
    name=CATALOG_STORE_PROVIDER,
    required_keys=[],
    strategy=MissingKeyStrategy.ERROR,
    # Seeded at startup: embedding every builtin tool on a fresh database took 41s,
    # paid by the first chat. Replicas serialize on the seed lock.
    auto_initialize=True,
)
async def initialize_catalog_store() -> CatalogStore:
    """Create the catalog store and sync the builtin tools, subagent pointers, triggers and knowledge base into it."""
    store = CatalogStore()
    await seed_tool_catalog(store, await get_tool_registry())
    await seed_trigger_catalog(store)
    await seed_knowledge_catalog(store)
    return store
