"""A "don't ask" rule on a tool no reviewer marked reaches the gate, and settings show it.

Real registry category, tool list, approval rules, preferences, policy and classification;
the user store, the Composio toolkit, the stored classification and the model are the seams.
"""

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool, StructuredTool
import pytest

from app.agents.tools.core.registry import ToolRegistry
from app.constants.hil import ApprovalRule
from app.models.hil_models import HILPreferences, HILToolRiskRecord
from app.services.hil.approval_rules import set_approval_rule
from app.services.hil.policy import PolicyAllow, call_policy
from app.services.tools.tools_service import get_integration_tool_list

USER = "6812f0b3c9a14e2b7d5a91cc"
TOOLKIT = "acme_crm"
TOOL = "ACME_CRM_DELETE_RECORD"


@dataclass
class UserStore:
    """The user repository's per-tool overrides, held in memory, and the classifier model."""

    model: AsyncMock
    overrides: dict[str, bool] = field(default_factory=dict)

    async def get(self, user_id: str) -> SimpleNamespace:
        return SimpleNamespace(hil_preferences=HILPreferences(tool_overrides=dict(self.overrides)))

    async def set_hil_tool_override(self, user_id: str, key: str, ask: bool | None) -> None:
        if ask is None:
            self.overrides.pop(key, None)
        else:
            self.overrides[key] = ask


def _tool() -> BaseTool:
    return StructuredTool.from_function(
        func=lambda record_id: None, name=TOOL, description="Delete a CRM record for good."
    )


@asynccontextmanager
async def _stack(stored: HILToolRiskRecord | None) -> AsyncGenerator[UserStore]:
    users = UserStore(model=AsyncMock(side_effect=AssertionError("the model was called")))
    registry = ToolRegistry()
    composio = SimpleNamespace(get_tools=AsyncMock(return_value=[_tool()]))
    with (
        patch("app.agents.tools.core.registry.get_composio_service", return_value=composio),
        patch.object(ToolRegistry, "_index_category_tools", new=AsyncMock()),
    ):
        await registry.register_provider_tools(TOOLKIT, TOOLKIT)
    with (
        patch("app.services.hil.preferences.user_repository", new=users),
        patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.services.hil.approval_rules.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.services.hil.classification.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.services.hil.classification.hil_tool_risk_repository.find_classification",
            new=AsyncMock(return_value=stored),
        ),
        patch("app.services.hil.classification.ainvoke_structured", new=users.model),
    ):
        yield users


@pytest.fixture
async def store() -> AsyncIterator[UserStore]:
    classified = HILToolRiskRecord(
        tool_name=TOOL, description_hash="h", is_destructive=True, rationale="deletes"
    )
    async with _stack(classified) as users:
        yield users


@pytest.fixture
async def unclassified() -> AsyncIterator[UserStore]:
    async with _stack(None) as users:
        yield users


async def _policy() -> object:
    tool = _tool()

    async def resolved() -> BaseTool:
        return tool

    return await call_policy(USER, TOOL, {}, resolved)


async def test_the_tool_list_shows_a_classified_tool_as_asking(store: UserStore) -> None:
    (row,) = await get_integration_tool_list(TOOLKIT)

    assert row.destructive is True


async def test_dont_ask_on_the_integration_lets_a_classified_tool_run(store: UserStore) -> None:
    await set_approval_rule(USER, rule=ApprovalRule.DONT_ASK, integration=TOOLKIT)

    assert store.overrides == {TOOL: False}
    assert await _policy() == PolicyAllow()


async def test_dont_ask_on_the_one_tool_lets_a_classified_tool_run(store: UserStore) -> None:
    await set_approval_rule(USER, rule=ApprovalRule.DONT_ASK, tool=TOOL)

    assert store.overrides == {TOOL: False}
    assert await _policy() == PolicyAllow()


async def test_the_tool_list_shows_an_unclassified_tool_as_asking_without_the_model(
    unclassified: UserStore,
) -> None:
    (row,) = await get_integration_tool_list(TOOLKIT)

    assert row.destructive is True
    unclassified.model.assert_not_awaited()


async def test_dont_ask_on_the_integration_lets_an_unclassified_tool_run(
    unclassified: UserStore,
) -> None:
    await set_approval_rule(USER, rule=ApprovalRule.DONT_ASK, integration=TOOLKIT)

    assert unclassified.overrides == {TOOL: False}
    assert await _policy() == PolicyAllow()
    unclassified.model.assert_not_awaited()


async def test_dont_ask_on_the_one_unclassified_tool_lets_it_run(unclassified: UserStore) -> None:
    await set_approval_rule(USER, rule=ApprovalRule.DONT_ASK, tool=TOOL)

    assert unclassified.overrides == {TOOL: False}
    assert await _policy() == PolicyAllow()
    unclassified.model.assert_not_awaited()
