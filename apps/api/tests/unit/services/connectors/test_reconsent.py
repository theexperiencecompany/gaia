"""Re-consent: a connection approves one spec; a later spec reads as needing a reconnect everywhere."""

from typing import Literal
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.integrations import IntegrationConnectionState, IntegrationStatus
from app.models.connector_models import ConnectorSpec
from app.models.integration_models import UserIntegrationDocument
from app.models.oauth_models import ManagedBy
from app.schemas.integrations.responses import MyIntegrationItem, MyIntegrationStatus
from app.services.integrations.user_integrations import get_user_integrations
from tests.connector_factories import approval_of, make_connector_doc, make_connector_spec

MODULE = "app.services.integrations.user_integrations"
USER_ID = "507f1f77bcf86cd799439011"
CONNECTOR_ID = "c0ffee00-0000-4000-8000-00000000000c"


async def _listed_status(approved: ConnectorSpec) -> IntegrationStatus:
    spec = make_connector_spec("cli")
    record = UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=CONNECTOR_ID,
        status=IntegrationStatus.CONNECTED,
        approved_connector=approval_of(approved, publisher_id=USER_ID),
    )
    with (
        patch(
            f"{MODULE}.user_integration_repository.list_for_user_newest_first",
            AsyncMock(return_value=[record]),
        ),
        patch(
            f"{MODULE}.integration_repository.find_by_ids",
            AsyncMock(return_value=[make_connector_doc(CONNECTOR_ID, USER_ID, spec)]),
        ),
        patch(f"{MODULE}.user_repository.find_by_ids", AsyncMock(return_value=[])),
    ):
        [listed] = (await get_user_integrations(USER_ID)).integrations
    return listed.status


async def test_a_connection_that_approved_an_older_spec_lists_as_expired() -> None:
    older = make_connector_spec("cli", capability="An older capability.")

    assert await _listed_status(older) is IntegrationStatus.EXPIRED


async def test_a_newer_build_of_someone_elses_connector_still_asks() -> None:
    older = make_connector_spec(
        "cli", install=[{"manager": "npm", "name": "gh", "version": "1.0.0"}]
    )

    assert await _listed_status(older) is IntegrationStatus.EXPIRED


async def test_a_connection_that_approved_the_current_spec_lists_as_connected() -> None:
    assert await _listed_status(make_connector_spec("cli")) is IntegrationStatus.CONNECTED


def _item(
    status: MyIntegrationStatus, managed_by: ManagedBy, source: Literal["platform", "custom"]
) -> MyIntegrationItem:
    return MyIntegrationItem.model_validate(
        {
            "id": "x",
            "name": "X",
            "description": "",
            "category": "developer",
            "source": source,
            "managed_by": managed_by,
            "status": status,
        }
    )


@pytest.mark.parametrize(
    ("status", "managed_by", "state"),
    [
        ("connected", "connector", IntegrationConnectionState.CONNECTED),
        ("expired", "connector", IntegrationConnectionState.EXPIRED),
        ("created", "connector", IntegrationConnectionState.DISCONNECTED),
        ("created", "mcp", IntegrationConnectionState.PENDING),
        ("not_connected", "composio", IntegrationConnectionState.DISCONNECTED),
    ],
)
def test_the_server_names_the_state_every_surface_renders(
    status: MyIntegrationStatus, managed_by: ManagedBy, state: IntegrationConnectionState
) -> None:
    item = _item(status, managed_by, "custom")

    assert item.connection_state is state
    assert item.model_dump(by_alias=True)["connectionState"] == state


@pytest.mark.parametrize(
    ("managed_by", "source", "removes"),
    [("mcp", "custom", True), ("connector", "custom", False), ("composio", "platform", False)],
)
def test_disconnect_removes_only_a_custom_mcp(
    managed_by: ManagedBy, source: Literal["platform", "custom"], removes: bool
) -> None:
    assert _item(IntegrationStatus.CONNECTED, managed_by, source).disconnect_removes is removes
