"""Lets in Mailroom, the founders' own email dashboard, and nobody else."""

from fastapi import Request

from app.config.settings import settings
from app.constants.broadcasts import MAILROOM_HEADER
from app.utils.errors import AppError
from app.utils.shared_secret import holds_secret


async def require_mailroom(request: Request) -> None:
    """Answer as if the route were not there, unless the caller holds this deployment's token."""
    if not holds_secret(request.headers.get(MAILROOM_HEADER), settings.MAILROOM_TOKEN):
        raise AppError(message="Not Found", status_code=404)
