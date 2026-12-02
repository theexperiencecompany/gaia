"""Publish tools: the mutation envelope reaches the publish service and maps its refusals."""

from unittest.mock import AsyncMock, patch

from langchain_core.runnables.config import RunnableConfig
import pytest

from app.agents.tools.integration_tool import publish_integration, unpublish_integration
from app.services.integrations.publish_service import PublishError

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
