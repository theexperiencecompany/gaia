"""
Trigger search service - semantic search over task triggers.

This module provides functionality to:
1. Search for triggers matching natural language queries using pgvector search
2. Check user connection status for integrations

Triggers are indexed into the catalog by trigger_catalog.py at startup.
"""

from app.constants.catalog import TRIGGERS_NAMESPACE
from app.constants.log_tags import LogTag
from app.db.vector.catalog_store import get_catalog_store
from app.models.trigger_config import (
    IndexedTriggerValue,
    TriggerSearchResult,
)
from shared.py.wide_events import log


class TriggerSearchService:
    """Service for searching and retrieving trigger information."""

    @classmethod
    async def search(
        cls,
        query: str,
        user_id: str,
        limit: int = 15,
    ) -> list[TriggerSearchResult]:
        """Search for triggers matching the query via semantic search, with connection status."""
        from app.services.oauth.oauth_service import check_integration_status

        store = await get_catalog_store()

        # Semantic search
        results = await store.asearch(
            (TRIGGERS_NAMESPACE,),
            query=query,
            limit=limit,
        )

        # Enrich with connection status
        enriched: list[TriggerSearchResult] = []
        checked_integrations: dict[str, bool] = {}

        for item in results:
            value = IndexedTriggerValue.model_validate(item.value)
            integration_id = value.integration_id

            # Cache connection checks per integration
            if integration_id not in checked_integrations:
                try:
                    is_connected = await check_integration_status(integration_id, user_id)
                    checked_integrations[integration_id] = is_connected
                except Exception as e:
                    log.warning(
                        f"{LogTag.WORKFLOW} Failed to check connection for",
                        integration_id=integration_id,
                        error=str(e),
                        error_type=type(e).__name__,
                        user_id=user_id,
                    )
                    checked_integrations[integration_id] = False

            enriched.append(
                TriggerSearchResult(
                    event=value.event,
                    name=value.name,
                    description=value.description,
                    integration_id=integration_id,
                    integration_name=value.integration_name,
                    is_connected=checked_integrations[integration_id],
                )
            )

        return enriched
