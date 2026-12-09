"""Default and constraint coverage for the custom-integration request model.

These fields are declared optional (default=) so callers such as the
connect_integration tool can omit them; the defaults are load-bearing (a
missing bearer_token must stay None, a new server must default to private), so
they are pinned here.
"""

from pydantic import ValidationError
import pytest

from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    Integration,
    IntegrationResponse,
)


def test_optional_fields_default_to_safe_values() -> None:
    req = CreateCustomIntegrationRequest(name="Sentry", server_url="https://mcp.sentry.dev/mcp")

    assert req.description is None
    assert req.requires_auth is False
    assert req.auth_type is None
    assert req.is_public is False  # a freshly-added server is private by default
    assert req.bearer_token is None  # no secret unless one is explicitly supplied
    assert req.category == "custom"


def test_description_over_the_length_cap_is_rejected() -> None:
    with pytest.raises(ValidationError):
        CreateCustomIntegrationRequest(
            name="Sentry", server_url="https://mcp.sentry.dev/mcp", description="x" * 501
        )


def test_an_integration_response_counts_no_clones_unless_the_read_knows_them() -> None:
    integration = Integration(
        integration_id="sentry",
        name="Sentry",
        description="Errors",
        category="custom",
        managed_by="internal",
    )

    assert IntegrationResponse.from_integration(integration).clone_count == 0
    assert IntegrationResponse.from_integration(integration, clone_count=3).clone_count == 3
