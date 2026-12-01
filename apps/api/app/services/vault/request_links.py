"""Open a secret request, mint its one-time link, and find it again for its owner.

Kept apart from saving (vault/requests.py) so the integration checker can send a link
without importing the connect paths that themselves import the checker.
"""

from datetime import UTC, datetime, timedelta
import uuid

from app.constants.one_time_links import OneTimeLinkKind
from app.constants.vault import SECRET_REQUEST_TTL_SECONDS
from app.db.repositories.one_time_links import one_time_link_repository
from app.db.repositories.secret_requests import secret_request_repository
from app.models.secret_request_models import SecretLinkBinding, SecretRequest
from app.schemas.vault import ConnectorKeyTarget, McpTokenTarget, SecretRequestTarget
from app.services.analytics_service import capture
from app.services.connectors.chat_notice import tell_secret_link
from app.services.one_time_links import mint_link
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
    """Mint the one-time link to a request's page: spent when its owner opens it, and dead with the request."""
    remaining = int((request.expires_at - datetime.now(UTC)).total_seconds())
    binding = SecretLinkBinding(user_id=request.user_id, request_id=request.id)
    url = await mint_link(OneTimeLinkKind.SECRET_REQUEST, binding, remaining)
    if url is None:
        raise SecretRequestNotFoundError("the link could not be stored")
    return url


async def owned_request(user_id: str, request_id: str) -> SecretRequest:
    """Return the user's live request; another user's reads exactly like a missing one."""
    request = await secret_request_repository.get(request_id)
    if request is None or request.user_id != user_id:
        raise SecretRequestNotFoundError(request_id)
    return request


async def open_link(user_id: str, code: str) -> SecretRequest:
    """Spend a link its owner opened and return its request; anyone else's open spends nothing.

    The page then holds the request id, which opens only under the owner's session and dies
    with the request, so a reload still shows the form while the link itself is gone.
    """
    binding = await one_time_link_repository.peek(
        OneTimeLinkKind.SECRET_REQUEST, code, SecretLinkBinding
    )
    if binding is None or binding.user_id != user_id:
        raise SecretRequestNotFoundError(code)
    request = await owned_request(user_id, binding.request_id)
    if (
        await one_time_link_repository.spend(
            OneTimeLinkKind.SECRET_REQUEST, code, SecretLinkBinding
        )
        is None
    ):
        raise SecretRequestNotFoundError(code)
    return request


async def send_connect_secret_link(
    target: ConnectorKeyTarget | McpTokenTarget,
    *,
    user_id: str,
    conversation_id: str,
    integration_name: str,
    ask_id: str,
) -> None:
    """Send a chat user the one-time link to the page where an integration's key or token goes."""
    request = await open_request(
        user_id, target, f"to connect {integration_name} to GAIA", conversation_id, by_link=True
    )
    await tell_secret_link(
        conversation_id, user_id, f"Connect {integration_name}", ask_id, await link_for(request)
    )
