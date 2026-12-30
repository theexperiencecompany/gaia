"""One custom integration as its card reads it, added by the viewer or not."""

from datetime import UTC, datetime

from tests.connector_factories import make_connector_spec

from app.constants.integrations import IntegrationStatus, ReadIssue, ToolsSetup
from app.models.connector_cards import ConnectorCardInfo
from app.models.integration_models import (
    IntegrationResponse,
    StoredIntegrationTool,
    UserIntegrationResponse,
)
from app.schemas.integrations.responses import CommunityIntegrationCreator, MyIntegrationItem
from app.services.integrations.my_integrations import custom_item

MAKER = "1" * 24
WHEN = datetime(2026, 12, 1, tzinfo=UTC)
MADE = IntegrationResponse(
    integration_id="abc",
    name="Ledger",
    description="Your books",
    category="finance",
    managed_by="mcp",
    source="custom",
    is_featured=True,
    display_priority=4,
    requires_auth=True,
    auth_type="oauth",
    tools=[StoredIntegrationTool(name="read", description="")],
    icon_url="https://ledger.test/icon.png",
    is_public=True,
    created_by=MAKER,
    published_at=WHEN,
    clone_count=3,
    slug="ledger-mcp-finance",
    creator={"name": "Ada", "picture": "https://ada.test/me.png"},
)
CARD = MyIntegrationItem(
    id="abc",
    name="Ledger",
    description="Your books",
    category="finance",
    source="custom",
    managed_by="mcp",
    status="not_connected",
    is_featured=True,
    display_priority=4,
    requires_auth=True,
    auth_type="oauth",
    tool_count=1,
    icon_url="https://ledger.test/icon.png",
    is_public=True,
    published_at=WHEN,
    clone_count=3,
    slug="ledger-mcp-finance",
    creator=CommunityIntegrationCreator(name="Ada", picture="https://ada.test/me.png"),
)


def test_one_nobody_added_is_not_connected_and_does_not_name_its_makers_id() -> None:
    assert custom_item(MADE) == CARD
    assert custom_item(MADE, viewer_id="2" * 24) == CARD


def test_one_the_viewer_added_carries_their_connection_and_their_own_id() -> None:
    added = UserIntegrationResponse(
        integration_id="abc",
        status=IntegrationStatus.EXPIRED,
        created_at=WHEN,
        connected_at=WHEN,
        expired_at=WHEN,
        last_verified_at=WHEN,
        tools_setup=ToolsSetup.FAILED,
        read_issue=ReadIssue.CONNECT_FAILED,
        no_longer_published=True,
        integration=MADE,
    )

    assert custom_item(MADE, added, viewer_id=MAKER) == CARD.model_copy(
        update={
            "status": IntegrationStatus.EXPIRED,
            "expired_at": WHEN,
            "last_verified_at": WHEN,
            "tools_setup": ToolsSetup.FAILED,
            "read_issue": ReadIssue.CONNECT_FAILED,
            "no_longer_published": True,
            "created_by": MAKER,
        }
    )


def test_a_connector_keeps_what_its_card_says_of_it() -> None:
    card = ConnectorCardInfo.from_spec(make_connector_spec(), from_catalog=False)

    assert custom_item(MADE.model_copy(update={"connector": card})).connector == card
