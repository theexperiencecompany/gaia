"""The link another service calls to start a task. The link itself is the key, so it is never logged."""

from datetime import UTC, datetime

from fastapi import APIRouter, Request, status

from app.api.v1.middleware.rate_limiter import limiter
from app.constants.tasks import WEBHOOK_BODY_MAX_BYTES, WEBHOOK_RATE_LIMIT
from app.schemas.tasks import WebhookAckResponse
from app.services.tasks.engine.calling import call_link
from app.utils.errors import create_error
from shared.py.wide_events import log

router = APIRouter()


@router.post("/webhook/task/{path_token}", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(WEBHOOK_RATE_LIMIT)
async def call_task_link(path_token: str, request: Request) -> WebhookAckResponse:
    """Take a request for a task: answered at once, whatever the task then does about it."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > WEBHOOK_BODY_MAX_BYTES:
            raise create_error("That request is too large", status_code=413)
    is_new = await call_link(path_token, request.headers, bytes(body), datetime.now(UTC))
    log.set(user_task={"operation": "webhook", "is_new": is_new, "body_bytes": len(body)})
    return WebhookAckResponse(accepted=is_new)
