"""Where the email Worker (apps/email-worker) reports an email it will not send."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException

from app.config.settings import settings
from app.constants.delivery_alerts import DeliveryFailureKind
from app.constants.notifications import NotificationChannel
from app.schemas.delivery_failures import (
    DeliveryFailure,
    DeliveryFailureAccepted,
    UndeliveredEmailReport,
)
from app.schemas.errors import error_responses
from app.services.delivery_alerts.reporting import queue_delivery_failure
from shared.py.wide_events import log

router = APIRouter()

_REPORTER = "email-worker"
_REASON = "email_not_sent"


def require_email_worker(authorization: Annotated[str, Header()] = "") -> None:
    """Admit only the holder of EMAIL_WORKER_TOKEN; without one set, nobody."""
    token = settings.EMAIL_WORKER_TOKEN
    if not token or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status_code=401, detail="Not the email Worker")


@router.post(
    "/webhook/email/undelivered",
    status_code=202,
    summary="Report Undelivered Email",
    description="Queue an email the Worker will not send for the delivery-alerts channel.",
    responses=error_responses({401: "Missing or wrong EMAIL_WORKER_TOKEN"}),
    dependencies=[Depends(require_email_worker)],
)
async def report_undelivered_email(body: UndeliveredEmailReport) -> DeliveryFailureAccepted:
    """Queue one unsent email for Slack alerting."""
    log.set(
        operation="report_undelivered_email",
        email_delivery_id=body.delivery_id,
        delivery_failure={"reason": _REASON, "error_code": body.code},
    )
    await queue_delivery_failure(
        DeliveryFailure(
            platform=NotificationChannel.EMAIL,
            kind=DeliveryFailureKind.SEND_FAILED,
            reason=_REASON,
            error_code=body.code,
            error_message=body.detail,
            envelope_id=body.delivery_id,
            reporter=_REPORTER,
        )
    )
    return DeliveryFailureAccepted()
