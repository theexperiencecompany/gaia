"""OAuthIntegration's connector invariant: connector_config exactly when managed_by is connector."""

from pydantic import ValidationError
import pytest

from app.models.connector_models import ConnectorSpec
from app.models.oauth_models import ManagedBy, OAuthIntegration
from tests.connector_factories import make_connector_spec


def _integration(managed_by: ManagedBy, connector_config: ConnectorSpec | None) -> OAuthIntegration:
    return OAuthIntegration(
        id="example",
        name="Example",
        description="Example",
        category="developer",
        provider="example",
        scopes=[],
        managed_by=managed_by,
        connector_config=connector_config,
    )


@pytest.mark.unit
class TestConnectorInvariant:
    def test_a_connector_with_its_spec_is_accepted(self) -> None:
        spec = make_connector_spec()
        assert _integration("connector", spec).connector_config == spec

    def test_a_connector_without_a_spec_is_rejected_by_name(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            _integration("connector", None)
        assert (
            "Integration 'example': a connector sets connector_config and nothing else does."
            in str(exc_info.value)
        )

    def test_a_spec_on_anything_but_a_connector_is_rejected(self) -> None:
        with pytest.raises(ValidationError) as exc_info:
            _integration("mcp", make_connector_spec())
        assert "a connector sets connector_config and nothing else does." in str(exc_info.value)
