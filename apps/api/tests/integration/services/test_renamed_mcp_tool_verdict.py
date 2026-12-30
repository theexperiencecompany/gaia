"""A verdict the gate stored for an MCP tool renamed for a name collision is the one settings lists.

Real naming, classification, gate and tool list; the verdict store, the stored tool list,
the registry and the model are the seams.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, patch

from langchain_core.tools import BaseTool
import pytest
from tests.mcp_tools import make_mcp_tool

from app.agents.tools.core.registry import CategoryRisk, ToolRegistry
from app.models.hil_models import HILToolRiskRecord
from app.models.integration_models import StoredIntegrationTool
from app.services.hil.classification import _ClassifyResult, tool_guard
from app.services.tools.tools_service import get_integration_tool_list

INTEGRATION = "int-1"
SERVER_NAME = "delete_item"
RENAMED = "example_delete_item"
SERVER_DESCRIPTION = "Deletes an item."


@dataclass
class VerdictStore:
    """The HIL verdict table in memory: the first verdict for a tool and description stays."""

    rows: dict[tuple[str, str], bool] = field(default_factory=dict)

    async def find_classification(
        self, key: str, description_hash: str
    ) -> HILToolRiskRecord | None:
        verdict = self.rows.get((key, description_hash))
        if verdict is None:
            return None
        return HILToolRiskRecord(
            tool_name=key, description_hash=description_hash, is_destructive=verdict
        )

    async def store_first_classification(self, record: HILToolRiskRecord) -> bool:
        return self.rows.setdefault(
            (record.tool_name, record.description_hash), record.is_destructive
        )


def _registry_holding(tools: list[BaseTool]) -> ToolRegistry:
    registry = ToolRegistry()
    if tools:
        registry._add_category(
            INTEGRATION, tools=tools, risk=CategoryRisk(read_tools=None, destructive_tools=None)
        )
    return registry


@pytest.fixture
def store() -> Iterator[VerdictStore]:
    verdicts = VerdictStore()
    with (
        patch("app.services.hil.classification.hil_tool_risk_repository", new=verdicts),
        patch(
            "app.services.hil.classification.ainvoke_structured",
            new=AsyncMock(return_value=_ClassifyResult(is_destructive=False, rationale="")),
        ),
    ):
        yield verdicts


@pytest.mark.parametrize("listed_from", ["stored_list", "registry"])
async def test_settings_lists_a_renamed_mcp_tool_with_the_verdict_the_gate_stored(
    store: VerdictStore, listed_from: str
) -> None:
    live = make_mcp_tool(
        SERVER_NAME, {}, description=SERVER_DESCRIPTION, integration_id=INTEGRATION, renamed=RENAMED
    )
    registry = _registry_holding([live] if listed_from == "registry" else [])
    stored = [StoredIntegrationTool(name=SERVER_NAME, description=SERVER_DESCRIPTION)]
    with (
        patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ),
        patch(
            "app.services.tools.tools_service.get_integration_tools",
            new=AsyncMock(return_value=stored),
        ),
    ):
        gated = await tool_guard(RENAMED, live)
        (row,) = await get_integration_tool_list(INTEGRATION)

    assert gated is None
    assert row.destructive is False
