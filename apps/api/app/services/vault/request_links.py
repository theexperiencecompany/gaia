"""Open a secret request, mint its short link, and find it again for its owner.

Kept apart from saving (vault/requests.py) so the integration checker can send a link
without importing the connect paths that themselves import the checker.
"""

from datetime import UTC, datetime, timedelta
import secrets
import uuid

from app.config.settings import settings
from app.constants.vault import (
    SECRET_REQUEST_CODE_BYTES,
    SECRET_REQUEST_PATH,
    SECRET_REQUEST_TTL_SECONDS,
)
from app.db.repositories.secret_requests import secret_request_repository
from app.models.secret_request_models import SecretRequest
from app.schemas.vault import SecretRequestTarget
from app.services.analytics_service import capture
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultSecretRequested


class SecretRequestNotFoundError(LookupError):
    """No live request with that id or code belongs to this user."""


async def open_request(
    user_id: str,
    target: SecretRequestTarget,
    reason: str,
    conversation_id: str | None,
    *,
    by_link: bool,
) -> SecretRequest:
    """Store a new request for the user."""
    request = SecretRequest(
        id=uuid.uuid4().hex,
        user_id=user_id,
        target=target,
        reason=reason,
        conversation_id=conversation_id,
        by_link=by_link,
        expires_at=datetime.now(UTC) + timedelta(seconds=SECRET_REQUEST_TTL_SECONDS),
    )
    if not await secret_request_repository.save(request, SECRET_REQUEST_TTL_SECONDS):
        raise SecretRequestNotFoundError("the request could not be stored")
    capture(UserId(user_id), VaultSecretRequested(kind=target.kind.value, by_link=by_link))
    return request


async def link_for(request: SecretRequest) -> str:
    """Mint the short link to a request's page: a code that names it and dies with it."""
    code = secrets.token_urlsafe(SECRET_REQUEST_CODE_BYTES)
    remaining = int((request.expires_at - datetime.now(UTC)).total_seconds())
    if remaining <= 0 or not await secret_request_repository.save_code(code, request.id, remaining):
        raise SecretRequestNotFoundError("the link could not be stored")
    return f"{settings.FRONTEND_URL.rstrip('/')}{SECRET_REQUEST_PATH}/{code}"


async def owned_request(user_id: str, request_id: str) -> SecretRequest:
    """Return the user's live request; another user's reads exactly like a missing one."""
    request = await secret_request_repository.get(request_id)
    if request is None or request.user_id != user_id:
        raise SecretRequestNotFoundError(request_id)
    return request


async def request_by_code(user_id: str, code: str) -> SecretRequest:
    request_id = await secret_request_repository.request_id_for(code)
    if request_id is None:
        raise SecretRequestNotFoundError(code)
    return await owned_request(user_id, request_id)
