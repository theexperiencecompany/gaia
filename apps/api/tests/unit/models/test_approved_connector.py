"""An approved connector copy reads back as the private connector the user approved."""

import pytest

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR, RUN_CONNECTOR_TOOL
from app.constants.integrations import IntegrationStatus
from app.models.integration_models import ApprovedConnector, UserIntegrationDocument
from tests.connector_factories import approval_of, make_connector_spec

PUBLISHER = "507f1f77bcf86cd799439011"


def test_the_copy_reads_as_a_private_custom_connector_that_runs_its_one_tool() -> None:
    spec = make_connector_spec("rest")
    copy = ApprovedConnector(
        name="Resend",
        description="Send email",
        icon_url="https://resend.com/icon.png",
        publisher_id=PUBLISHER,
        spec=spec,
    )

    integration = copy.as_integration("conn-1")

    assert (
        integration.integration_id,
        integration.name,
        integration.description,
        integration.category,
        integration.managed_by,
        integration.source,
        integration.is_public,
        integration.created_by,
        integration.connector_config,
        integration.requires_auth,
        integration.auth_type,
        integration.icon_url,
    ) == (
        "conn-1",
        "Resend",
        "Send email",
        CONNECTOR_CATEGORY,
        MANAGED_BY_CONNECTOR,
        "custom",
        False,
        PUBLISHER,
        spec,
        True,
        "bearer",
        "https://resend.com/icon.png",
    )
    assert [tool.name for tool in integration.tools] == [RUN_CONNECTOR_TOOL]


@pytest.mark.parametrize("shipped", [True, False])
@pytest.mark.parametrize(
    ("status", "approved", "covers"),
    [
        pytest.param(IntegrationStatus.CONNECTED, True, True, id="connected and approved"),
        pytest.param(IntegrationStatus.CONNECTED, False, False, id="never approved"),
        pytest.param(IntegrationStatus.EXPIRED, True, False, id="its sign-in died"),
        pytest.param(IntegrationStatus.CREATED, True, False, id="disconnected"),
    ],
)
def test_an_approval_covers_a_spec_only_while_the_connection_is_live(
    status: IntegrationStatus, approved: bool, covers: bool, shipped: bool
) -> None:
    spec = make_connector_spec("rest")
    record = UserIntegrationDocument(
        user_id=PUBLISHER,
        integration_id="conn-1",
        status=status,
        approved_connector=approval_of(spec) if approved else None,
    )

    assert record.approves_connector(spec, shipped=shipped) is covers
