"""A custom integration's edit can never publish it; only the publish checks can."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.models.integration_models import Integration, UpdateCustomIntegrationRequest
from app.services.integrations.custom_crud import update_custom_integration

pytestmark = pytest.mark.unit

_USER_ID = "507f1f77bcf86cd799439011"
_INTEGRATION_ID = "custom-int-uuid-456"


def _custom_integration() -> Integration:
    return Integration.model_validate(
        {
            "integration_id": _INTEGRATION_ID,
            "name": "Custom MCP",
            "description": "A custom integration",
            "category": "custom",
            "managed_by": "mcp",
            "source": "custom",
            "is_public": False,
            "created_by": _USER_ID,
            "requires_auth": False,
            "auth_type": "none",
            "mcp_config": {
                "server_url": "https://mcp.example.com/v1",
                "requires_auth": False,
                "auth_type": "none",
            },
            "tools": [],
            "icon_url": None,
            "display_priority": 0,
            "is_featured": False,
            "created_at": datetime.now(UTC),
            "clone_count": 0,
        }
    )


@pytest.mark.regression
async def test_an_edit_cannot_publish_only_the_publish_checks_can() -> None:
    with (
        patch("app.services.integrations.custom_crud.integration_repository") as mock_repo,
        patch(
            "app.db.repositories.user_integrations.user_integration_repository.user_ids_with_integration",
            AsyncMock(return_value=[]),
        ),
    ):
        mock_repo.get_custom_for_user = AsyncMock(return_value=_custom_integration())
        mock_repo.update = AsyncMock(return_value=_custom_integration())

        request = UpdateCustomIntegrationRequest.model_validate(
            {"description": "new desc", "is_public": True}
        )
        result = await update_custom_integration(_USER_ID, _INTEGRATION_ID, request)

    assert result is not None
    update_arg = mock_repo.update.call_args[0][1]
    assert update_arg.description == "new desc"
    assert "is_public" not in update_arg.model_dump(exclude_unset=True)
