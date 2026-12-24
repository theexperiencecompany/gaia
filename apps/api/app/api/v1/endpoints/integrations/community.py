"""Community/public integration routes."""

from fastapi import APIRouter, HTTPException

from app.constants.log_tags import LogTag
from app.schemas.errors import error_responses
from app.schemas.integrations.responses import CommunityListResponse
from app.services.integrations.community_service import (
    list_community_integrations as list_community,
)
from shared.py.wide_events import log

router = APIRouter()


@router.get("", responses=error_responses({500: "Failed to fetch community integrations"}))
async def list_community_integrations(
    sort: str = "popular",
    category: str = "all",
    limit: int = 20,
    offset: int = 0,
    search: str | None = None,
) -> CommunityListResponse:
    try:
        log.set(operation="list_community_integrations", category=category)
        result = await list_community(sort, category, limit, offset, search)
        log.set(result_count=len(result.integrations) if hasattr(result, "integrations") else 0)
        log.set(outcome="success")
        return result
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error fetching community integrations",
            error_type=type(e).__name__,
            error=str(e),
        )
        raise HTTPException(status_code=500, detail="Failed to fetch community integrations") from e
