"""The trigger half of the catalog: every task trigger an integration registers."""

from langgraph.store.base import PutOp

from app.config.oauth_config import all_integrations
from app.constants.catalog import TRIGGERS_NAMESPACE
from app.db.vector.catalog_seed import seed_catalog
from app.db.vector.catalog_store import CatalogStore
from app.models.oauth_models import OAuthIntegration
from app.models.trigger_config import TriggerConfig


def _rich_description(integration: OAuthIntegration, trigger: TriggerConfig) -> str:
    return (
        f"{trigger.name}. "
        f"{trigger.description or ''}. "
        f"Integration: {integration.name}. "
        f"Category: {integration.category or 'general'}."
    )


def _trigger_docs() -> list[PutOp]:
    """One document per event GAIA can listen for, keyed by its own name for it."""
    return [
        PutOp(
            namespace=(TRIGGERS_NAMESPACE,),
            key=trigger.trigger_schema.slug,
            value={
                "event": trigger.trigger_schema.slug,
                "name": trigger.name,
                "description": trigger.description,
                "integration_id": integration.id,
                "integration_name": integration.name,
                "category": integration.category,
                "rich_description": _rich_description(integration, trigger),
            },
            index=["rich_description"],
        )
        for integration in all_integrations()
        for trigger in integration.associated_triggers or []
        if trigger.trigger_schema is not None
    ]


async def seed_trigger_catalog(store: CatalogStore) -> None:
    """Sync the trigger documents with the integrations' registered triggers."""
    await seed_catalog(
        store, _trigger_docs(), namespaces=[TRIGGERS_NAMESPACE], lock_name=TRIGGERS_NAMESPACE
    )
