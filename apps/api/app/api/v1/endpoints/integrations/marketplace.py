"""Marketplace integration routes."""

from fastapi import APIRouter, HTTPException

from app.constants.log_tags import LogTag
from app.models.integration_models import IntegrationResponse, MarketplaceResponse
from app.schemas.errors import error_responses
from app.services.integrations.marketplace import (
    get_all_integrations,
    get_integration_details,
)
from shared.py.wide_events import log

router = APIRouter()


@router.get("", responses=error_responses({500: "Failed to fetch integrations"}))
async def list_marketplace_integrations(category: str | None = None) -> MarketplaceResponse:
    try:
        log.set(operation="list_marketplace_integrations", category=category)
        result = await get_all_integrations(category=category)
        log.set(result_count=len(result.integrations) if hasattr(result, "integrations") else 0)
        log.set(outcome="success")
        return result
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error fetching marketplace",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to fetch integrations") from e


@router.get("/{integration_id}", responses=error_responses({404: "Integration not found"}))
async def get_marketplace_integration(integration_id: str) -> IntegrationResponse:
    log.set(operation="get_marketplace_integration", integration_id=integration_id)
    integration = await get_integration_details(integration_id, public_only=True)
    if not integration:
        raise HTTPException(status_code=404, detail="Integration not found")
    log.set(integration_name=integration.name if hasattr(integration, "name") else None)
    log.set(outcome="success")
    return integration
