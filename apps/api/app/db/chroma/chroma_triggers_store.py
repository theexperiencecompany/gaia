"""ChromaDB-backed store for workflow triggers.

This module provides persistent, hash-based trigger indexing similar to
chroma_tools_store.py. Triggers are indexed with embeddings for semantic search
and only updated when their configuration changes.
"""

import hashlib
from typing import NotRequired, TypedDict, cast

from chromadb.api.models.AsyncCollection import AsyncCollection
from chromadb.api.types import GetResult
from langgraph.store.base import PutOp

from app.agents.tools.core.store import embedding_dims
from app.config.oauth_config import all_integrations
from app.constants.chroma import CHROMA_TRIGGERS_STORE_COLLECTION, ChromaProviderKey
from app.constants.log_tags import LogTag
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers
from app.db.chroma.chromadb import ChromaClient
from app.models.oauth_models import OAuthIntegration
from app.models.trigger_config import TriggerConfig
from shared.py.wide_events import VectorContext, log

from .chroma_store import ChromaStore
from .index_warmup import run_index_warmup

# Namespace for workflow triggers in the store
TRIGGERS_NAMESPACE = "workflow_triggers"


class IndexedTriggerEntry(TypedDict):
    """One trigger as the diff sees it: its config hash plus what the put value persists."""

    hash: str
    slug: str
    name: str
    description: str | None
    integration_id: str
    integration_name: str
    category: NotRequired[str | None]
    rich_description: str


class ExistingTriggerEntry(TypedDict):
    """A trigger row read back from Chroma; only its hash matters to the diff."""

    hash: str
    namespace: str


class IndexedTriggerMetadata(TypedDict, total=False):
    """The Chroma metadata key the diff reads back; ChromaStore._put_row writes it."""

    trigger_hash: str


def _compute_trigger_hash(integration_id: str, trigger: TriggerConfig) -> str:
    """Compute a SHA256 hash of the trigger's configuration."""
    # Include all relevant trigger fields in the hash
    content_parts = [
        trigger.slug,
        trigger.name,
        trigger.description or "",
        integration_id,
    ]

    # Include schema if available
    if trigger.workflow_trigger_schema and trigger.workflow_trigger_schema.config_schema:
        schema_str = str(trigger.workflow_trigger_schema.config_schema)
        content_parts.append(schema_str)

    content = "::".join(content_parts)
    return hashlib.sha256(content.encode()).hexdigest()


def _build_trigger_description(integration: OAuthIntegration, trigger: TriggerConfig) -> str:
    """Build the description string used for semantic embedding."""
    return (
        f"{trigger.name}. "
        f"{trigger.description or ''}. "
        f"Integration: {integration.name}. "
        f"Category: {integration.category or 'general'}."
    )


def _get_current_triggers_with_hashes() -> dict[str, IndexedTriggerEntry]:
    """Map every registered trigger's slug to its hash and persisted fields."""
    current_triggers: dict[str, IndexedTriggerEntry] = {}

    for integration in all_integrations():
        if not integration.associated_triggers:
            continue

        for trigger in integration.associated_triggers:
            trigger_hash = _compute_trigger_hash(integration.id, trigger)
            rich_description = _build_trigger_description(integration, trigger)

            current_triggers[trigger.slug] = IndexedTriggerEntry(
                hash=trigger_hash,
                slug=trigger.slug,
                name=trigger.name,
                description=trigger.description,
                integration_id=integration.id,
                integration_name=integration.name,
                category=integration.category,
                rich_description=rich_description,
            )

    return current_triggers


async def _get_existing_triggers_from_chroma(
    collection: AsyncCollection,
) -> dict[str, ExistingTriggerEntry]:
    """Fetch existing triggers (slug -> hash/metadata) from the ChromaDB collection."""
    existing_triggers: dict[str, ExistingTriggerEntry] = {}

    try:
        existing_data: GetResult = await collection.get(include=["metadatas"])
        if existing_data and existing_data.get("ids") and existing_data.get("metadatas"):
            for doc_id, metadata in zip(existing_data["ids"], existing_data["metadatas"] or []):
                if metadata and "::" in doc_id:
                    trigger_metadata: IndexedTriggerMetadata = cast(
                        IndexedTriggerMetadata, metadata
                    )
                    parts = doc_id.split("::")
                    namespace = parts[0] if len(parts) > 1 else "default"
                    trigger_slug = parts[-1]

                    # Only consider triggers from our namespace
                    if namespace != TRIGGERS_NAMESPACE:
                        continue

                    existing_triggers[trigger_slug] = ExistingTriggerEntry(
                        hash=trigger_metadata.get("trigger_hash", ""),
                        namespace=namespace,
                    )
    except Exception as e:
        log.warning(
            f"{LogTag.CHROMA} Error fetching existing triggers, will register all triggers",
            error=str(e),
            error_type=type(e).__name__,
        )

    return existing_triggers


def _compute_trigger_diff(
    current_triggers: dict[str, IndexedTriggerEntry],
    existing_triggers: dict[str, ExistingTriggerEntry],
) -> tuple[list[tuple[str, IndexedTriggerEntry]], list[str]]:
    """Diff current vs. existing triggers by hash into (to_upsert, to_delete)."""
    triggers_to_upsert: list[tuple[str, IndexedTriggerEntry]] = []
    triggers_to_delete: list[str] = []

    # Find new or modified triggers
    for trigger_slug, trigger_data in current_triggers.items():
        existing: ExistingTriggerEntry | None = existing_triggers.get(trigger_slug)
        existing_hash = existing["hash"] if existing else None
        if existing_hash != trigger_data["hash"]:
            triggers_to_upsert.append((trigger_slug, trigger_data))

    # Find deleted triggers
    for existing_slug in existing_triggers:
        if existing_slug not in current_triggers:
            triggers_to_delete.append(existing_slug)

    return triggers_to_upsert, triggers_to_delete


def _put_value(trigger: IndexedTriggerEntry) -> dict[str, str | None]:
    """Build the persisted value for one trigger: its fields plus the hash the diff reads back."""
    return {
        "slug": trigger["slug"],
        "name": trigger["name"],
        "description": trigger["description"],
        "integration_id": trigger["integration_id"],
        "integration_name": trigger["integration_name"],
        "category": trigger.get("category", ""),
        "rich_description": trigger["rich_description"],
        "trigger_hash": trigger["hash"],
    }


def _build_put_operations(
    triggers_to_upsert: list[tuple[str, IndexedTriggerEntry]],
    triggers_to_delete: list[str],
) -> list[PutOp]:
    """Build PutOp operations for upserting and deleting triggers."""
    put_ops = []

    # Add upsert operations
    for trigger_slug, trigger_data in triggers_to_upsert:
        put_ops.append(
            PutOp(
                namespace=(TRIGGERS_NAMESPACE,),
                key=trigger_slug,
                value=_put_value(trigger_data),
                index=["rich_description"],
            )
        )

    # Add delete operations
    for trigger_slug in triggers_to_delete:
        put_ops.append(
            PutOp(
                namespace=(TRIGGERS_NAMESPACE,),
                key=trigger_slug,
                value=None,
            )
        )

    return put_ops


@lazy_provider(
    name="chroma_triggers_store",
    required_keys=[],
    strategy=MissingKeyStrategy.WARN,
    warning_message=(
        "Workflow trigger search disabled — it needs the embeddings backend "
        "(a Google API key, or the built-in keyless local fastembed fallback "
        "when even that fails to load). Everything else works; agents get a "
        "clear 'unavailable' answer from the search_triggers tool."
    ),
    auto_initialize=True,
)
async def initialize_chroma_triggers_store() -> ChromaStore:
    """Initialize and return the ChromaDB-backed triggers store, updating only changed triggers.

    Compares current triggers with stored hashes and writes only new, changed,
    or deleted ones. WARN semantics on purpose: without an embeddings provider
    this degrades to a boot warning and an unavailable search_triggers tool
    instead of aborting the whole server.
    """
    chroma_client = await ChromaClient.get_client()
    # Registered by init_embeddings() in app/agents/tools/core/store.py —
    # Google when a key exists, LOCAL fastembed on a bare self-host. The
    # two backends have different vector sizes; the instance declares its own.
    embeddings = await providers.aget(ChromaProviderKey.EMBEDDINGS)

    if embeddings is None:
        raise RuntimeError("Embeddings not available for triggers store")

    dims = embedding_dims(embeddings)

    store = ChromaStore(
        client=chroma_client,
        collection_name=CHROMA_TRIGGERS_STORE_COLLECTION,
        index={
            "embed": embeddings,
            "dims": dims,
            "fields": ["rich_description"],
        },
    )

    collection = await store._get_collection()

    current_triggers = _get_current_triggers_with_hashes()
    log.set(
        vector=VectorContext(
            operation="upsert",
            collection=CHROMA_TRIGGERS_STORE_COLLECTION,
        )
    )
    log.info(
        f"{LogTag.CHROMA} Found triggers to manage", current_triggers_count=len(current_triggers)
    )

    existing_triggers = await _get_existing_triggers_from_chroma(collection)

    triggers_to_upsert, triggers_to_delete = _compute_trigger_diff(
        current_triggers, existing_triggers
    )
    log.set_ns("vector", embedded_count=len(triggers_to_upsert))

    if not triggers_to_upsert and not triggers_to_delete:
        log.info(f"{LogTag.CHROMA} ChromaDB triggers store is up-to-date, no changes needed")
        return store

    log.info(
        f"{LogTag.CHROMA} Updating ChromaDB triggers store: to upsert, to delete",
        triggers_to_upsert_count=len(triggers_to_upsert),
        triggers_to_delete_count=len(triggers_to_delete),
    )

    put_ops = _build_put_operations(triggers_to_upsert, triggers_to_delete)
    await run_index_warmup(store, put_ops, context="triggers_store")

    return store


async def get_triggers_store() -> ChromaStore:
    store = await providers.aget("chroma_triggers_store")
    if store is None:
        raise RuntimeError("Triggers store not initialized")
    # aget() is typed Any | None; "chroma_triggers_store" is always registered
    # as a ChromaStore instance (see initialize_chroma_triggers_store above).
    return cast(ChromaStore, store)
