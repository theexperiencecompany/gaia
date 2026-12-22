"""Publish tools: the mutation envelope reaches the publish service and maps its refusals."""

from unittest.mock import AsyncMock, patch

from langchain_core.runnables.config import RunnableConfig
import pytest

from app.agents.tools.integration_tool import (
    _publish_integration,
    _unpublish_integration,
    publish_integration,
    unpublish_integration,
)
from app.services.integrations.publish_service import PublishError
from app.utils.errors import AppError

MODULE = "app.agents.tools.integration_tool"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"metadata": {"user_id": USER_ID}}
INTEGRATION_ID = "e06837fa-13e2-4459-b8cd-d6ce0a9d34f9"


@pytest.fixture(autouse=True)
def _quiet():
    with patch(f"{MODULE}.log"):
        yield


async def test_publish_returns_the_marketplace_url() -> None:
    with (
        patch(
            f"{MODULE}.publish_custom_integration",
            AsyncMock(return_value="/marketplace/product-hunt"),
        ) as publish,
        patch(f"{MODULE}.settings") as settings,
    ):
        settings.FRONTEND_URL = "https://heygaia.io/"
        result = await publish_integration.ainvoke(
            {"integration_id": INTEGRATION_ID}, config=CONFIG
        )

    publish.assert_awaited_once_with(INTEGRATION_ID, USER_ID)
    assert result == (
        "Published. It is live in the community marketplace at "
        "https://heygaia.io/marketplace/product-hunt"
    )


async def test_publish_refusal_becomes_an_error_the_agent_reads() -> None:
    with patch(
        f"{MODULE}.publish_custom_integration",
        AsyncMock(side_effect=PublishError("Only custom integrations can be published")),
    ):
        result = await publish_integration.ainvoke(
            {"integration_id": INTEGRATION_ID}, config=CONFIG
        )

    assert result == "Error: Only custom integrations can be published"


async def test_unpublish_confirms_and_reaches_the_service() -> None:
    with patch(f"{MODULE}.unpublish_custom_integration", AsyncMock()) as unpublish:
        result = await unpublish_integration.ainvoke(
            {"integration_id": INTEGRATION_ID}, config=CONFIG
        )

    unpublish.assert_awaited_once_with(INTEGRATION_ID, USER_ID)
    assert result == "Unpublished. It is no longer listed in the community marketplace."


async def test_publish_refusal_keeps_the_service_status_and_message() -> None:
    with patch(
        f"{MODULE}.publish_custom_integration",
        AsyncMock(side_effect=PublishError("You can only publish integrations you created", 403)),
    ):
        with pytest.raises(AppError) as raised:
            await _publish_integration(USER_ID, INTEGRATION_ID)

    assert raised.value.message == "You can only publish integrations you created"
    assert raised.value.status_code == 403


async def test_unpublish_refusal_keeps_the_service_status_and_message() -> None:
    with patch(
        f"{MODULE}.unpublish_custom_integration",
        AsyncMock(side_effect=PublishError("Integration is not currently published", 400)),
    ):
        with pytest.raises(AppError) as raised:
            await _unpublish_integration(USER_ID, INTEGRATION_ID)

    assert raised.value.message == "Integration is not currently published"
    assert raised.value.status_code == 400


async def test_publish_strips_a_trailing_slash_and_keeps_any_other_last_character() -> None:
    with (
        patch(
            f"{MODULE}.publish_custom_integration",
            AsyncMock(return_value="/marketplace/product-hunt"),
        ),
        patch(f"{MODULE}.settings") as settings,
    ):
        settings.FRONTEND_URL = "https://heygaia.io/X/"
        result = await _publish_integration(USER_ID, INTEGRATION_ID)

    assert result.endswith("at https://heygaia.io/X/marketplace/product-hunt")
