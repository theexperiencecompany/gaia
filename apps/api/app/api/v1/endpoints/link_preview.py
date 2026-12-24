"""Public link previews: the hover card for a link, without a session."""

from typing import Annotated

from fastapi import APIRouter, Query, Request

from app.api.v1.middleware.rate_limiter import limiter
from app.constants.link_preview import LINK_PREVIEW_PER_HOUR, LINK_PREVIEW_PER_MINUTE
from app.models.search_models import URLResponse
from app.services.link_preview_service import public_link_preview
from shared.py.wide_events import log

router = APIRouter()


@router.get("/link-preview")
@limiter.route(f"{LINK_PREVIEW_PER_MINUTE}/minute")
@limiter.route(f"{LINK_PREVIEW_PER_HOUR}/hour")
async def link_preview(
    request: Request,  # noqa: ARG001 -- slowapi requires request in the handler signature
    url: Annotated[str, Query(description="An https link to an allowlisted host.")],
) -> URLResponse:
    """Return the preview of one link on the public allowlist; no login needed."""
    log.set(search={"mode": "public_link_preview"})
    return await public_link_preview(url)
