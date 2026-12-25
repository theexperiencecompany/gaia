"""A connect request carries an MCP server's token in its key field, and still in the legacy top-level one."""

import pytest

from app.schemas.integrations.requests import ConnectIntegrationRequest


@pytest.mark.parametrize(
    ("body", "token"),
    [
        ({"connector_fields": {"bearer_token": "from-field"}}, "from-field"),
        ({"bearer_token": "legacy"}, "legacy"),
        (
            {"connector_fields": {"bearer_token": "from-field"}, "bearer_token": "legacy"},
            "from-field",
        ),
        ({"connector_fields": {"api_key": "a-connector-key"}}, None),
        ({}, None),
    ],
)
def test_the_mcp_token_comes_from_the_key_field_else_the_legacy_one(
    body: dict[str, object], token: str | None
) -> None:
    assert ConnectIntegrationRequest.model_validate(body).mcp_token == token
