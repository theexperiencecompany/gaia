"""A public integration page offers the connect methods its auth type implies."""

import pytest

from app.models.connector_cards import (
    KeyMethodCard,
)
from app.schemas.integrations.responses import PublicIntegrationDetailResponse


def _detail(auth_type: str | None) -> PublicIntegrationDetailResponse:
    return PublicIntegrationDetailResponse.model_validate(
        {
            "integration_id": "linear",
            "slug": "linear",
            "name": "Linear",
            "description": "Issues",
            "category": "productivity",
            "auth_type": auth_type,
        }
    )


def test_a_bearer_mcp_server_offers_its_one_token() -> None:
    (method,) = _detail("bearer").connect_methods

    assert isinstance(method, KeyMethodCard)
    assert [field.label for field in method.fields] == ["API token"]


@pytest.mark.parametrize("auth_type", [None, "oauth", "none"])
def test_a_server_that_takes_no_token_offers_no_method(auth_type: str | None) -> None:
    assert _detail(auth_type).connect_methods == []
