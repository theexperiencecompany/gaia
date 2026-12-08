"""A mail-provider failure must never cost a user their support request."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.models.support_models import (
    SupportRequestCreate,
    SupportRequestDocument,
    SupportRequestType,
)
from app.services.support_service import create_support_request
from app.utils.redis_utils import RedisPoolManager

USER_ID = "6ac74a19fa5dfaf1f5770471"


@pytest.fixture
def stored_requests():
    """Fake the repository: create echoes the document back, delete is observable."""
    repo = AsyncMock()

    async def _create(doc: SupportRequestDocument) -> SupportRequestDocument:
        doc.updated_at = datetime.now(UTC)
        return doc

    repo.create.side_effect = _create
    with patch("app.services.support_service.support_request_repository", repo):
        yield repo


@pytest.mark.regression
async def test_a_failing_mail_provider_leaves_the_request_saved_and_the_submission_successful(
    stored_requests,
):
    pool = AsyncMock()
    with (
        patch(
            "app.services.email.senders.send_email",
            new_callable=AsyncMock,
            side_effect=RuntimeError("mail provider down"),
        ),
        patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=pool)),
    ):
        result = await create_support_request(
            SupportRequestCreate(
                type=SupportRequestType.SUPPORT,
                title="Cannot log in",
                description="The login page keeps spinning forever.",
            ),
            user_id=USER_ID,
            user_email="user@example.com",
        )

    assert result.success is True
    assert result.ticket_id is not None
    stored_requests.create.assert_awaited_once()
    stored_requests.delete.assert_not_awaited()
