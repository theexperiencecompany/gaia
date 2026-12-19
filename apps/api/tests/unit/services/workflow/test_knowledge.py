"""The workflow assistant's one-line hint of the integrations the user has connected."""

from unittest.mock import AsyncMock, patch

from app.constants.integrations import IntegrationStatus
from app.schemas.integrations.responses import (
    MyIntegrationItem,
    MyIntegrationsResponse,
    MyIntegrationStatus,
)
from app.services.workflow.knowledge import build_connected_integrations_hint
from tests.factories import make_user_id

MODULE = "app.services.workflow.knowledge"


def _item(integration_id: str, name: str, status: MyIntegrationStatus) -> MyIntegrationItem:
    return MyIntegrationItem(
        id=integration_id,
        name=name,
        description="",
        category="productivity",
        source="platform",
        managed_by="composio",
        status=status,
    )


async def _hint_for(*items: MyIntegrationItem, linked: tuple[str, ...] = ()) -> str:
    user_id = make_user_id()
    mine = MyIntegrationsResponse(integrations=list(items), total=len(items))
    chats = {platform: {"platform": platform, "id": f"{platform}-1"} for platform in linked}
    with (
        patch(f"{MODULE}.get_my_integrations", AsyncMock(return_value=mine)) as get_mine,
        patch(
            f"{MODULE}.PlatformLinkService.get_linked_platforms", AsyncMock(return_value=chats)
        ) as get_linked,
    ):
        hint = await build_connected_integrations_hint(user_id)
    get_mine.assert_awaited_once_with(user_id)
    get_linked.assert_awaited_once_with(user_id)
    return hint


async def test_the_hint_names_only_the_integrations_that_are_connected() -> None:
    hint = await _hint_for(
        _item("gmail", "Gmail", IntegrationStatus.CONNECTED),
        _item("notion", "Notion", IntegrationStatus.CREATED),
        _item("slack", "Slack", "not_connected"),
        _item("github", "GitHub", IntegrationStatus.CONNECTED),
    )

    assert hint.splitlines()[1] == "Gmail (`gmail`), GitHub (`github`)"


async def test_a_user_with_nothing_connected_reads_none_yet() -> None:
    hint = await _hint_for(_item("notion", "Notion", IntegrationStatus.CREATED))

    assert hint.splitlines()[1] == "(none yet)"


async def test_the_hint_tells_the_model_which_tools_to_ask_for_ids_capabilities_and_triggers() -> (
    None
):
    hint = await _hint_for(_item("gmail", "Gmail", IntegrationStatus.CONNECTED))

    assert "call find_integrations, search_integration_tools, and search_triggers" in hint


async def test_the_chat_apps_the_user_is_linked_on_are_where_the_result_reaches_them() -> None:
    """Regression: asked to remind the user "in this Telegram chat", the assistant asked them to connect Telegram."""
    hint = await _hint_for(
        _item("gmail", "Gmail", IntegrationStatus.CONNECTED), linked=("telegram", "whatsapp")
    )

    assert hint == (
        "# Connected integrations (ground truth for THIS user)\n"
        "Gmail (`gmail`)\n\n"
        "Build the workflow around what is connected. For exact integration ids, "
        "tool capabilities, or triggers, call find_integrations, "
        "search_integration_tools, and search_triggers; never guess them. Suggest "
        "connecting a not-connected integration only when the user named it and the "
        "workflow cannot run without it.\n\n"
        "# Chat apps the user talks to GAIA on\n"
        "Telegram, WhatsApp\n\n"
        "Sending the result to the user, in a chat app or the GAIA app, is the workflow's "
        "delivery and needs no integration: GAIA sends every run's result to where the user is "
        'reached. So "remind me", "send it to me" or "in this Telegram chat" never '
        "puts that chat app in integration_ids, and never asks the user to connect it."
    )


async def test_a_user_on_no_chat_app_is_reached_in_the_gaia_app() -> None:
    hint = await _hint_for()

    assert "# Chat apps the user talks to GAIA on\n(none: the GAIA app only)\n" in hint
