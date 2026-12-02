"""Secret requests are cached under their own key prefix, for the lifetime they are given."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from app.constants.vault import SECRET_REQUEST_KEY_PREFIX
from app.db.repositories.secret_requests import secret_request_repository
from app.models.secret_request_models import SecretRequest
from app.schemas.vault import ConnectorKeyTarget

MODULE = "app.db.repositories.secret_requests"


def _request() -> SecretRequest:
    return SecretRequest(
        id="req-1",
        user_id="507f1f77bcf86cd799439011",
        target=ConnectorKeyTarget(integration_id="github"),
        reason="to read your repos",
        conversation_id=None,
        by_link=False,
        expires_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


async def test_a_request_is_saved_under_its_prefixed_id_for_the_ttl_given() -> None:
    request = _request()
    with patch(f"{MODULE}.set_cache", new=AsyncMock(return_value=True)) as stored:
        assert await secret_request_repository.save(request, 1800) is True

    stored.assert_awaited_once_with(
        f"{SECRET_REQUEST_KEY_PREFIX}req-1", request, ttl=1800, model=SecretRequest
    )


async def test_a_request_is_read_back_from_its_prefixed_id() -> None:
    request = _request()
    with patch(f"{MODULE}.get_cache", new=AsyncMock(return_value=request)) as read:
        assert await secret_request_repository.get("req-1") is request

    read.assert_awaited_once_with(f"{SECRET_REQUEST_KEY_PREFIX}req-1", SecretRequest)


async def test_a_request_is_deleted_by_its_prefixed_id() -> None:
    with patch(f"{MODULE}.delete_cache", new=AsyncMock()) as deleted:
        await secret_request_repository.delete("req-1")

    deleted.assert_awaited_once_with(f"{SECRET_REQUEST_KEY_PREFIX}req-1")
