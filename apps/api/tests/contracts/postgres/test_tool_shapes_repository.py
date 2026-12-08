"""ToolShapesRepository on real Postgres: one shape per tool and integration, shared when global."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration

from app.db.repositories.tool_shapes import ToolShapesRepository

TOOL = "search_records"
SERVER = "crm-123"
SCHEMA: dict[str, object] = {"type": "object"}


async def test_a_global_tool_keeps_one_shape_counting_every_call(pg_engine: AsyncEngine) -> None:
    repo = ToolShapesRepository()

    await repo.record(None, TOOL, SCHEMA)
    await repo.record(None, TOOL, SCHEMA)

    shape = await repo.get_shape(None, TOOL)
    assert shape is not None
    assert shape.call_count == 2


async def test_an_mcp_tools_shape_is_kept_apart_and_deleted_with_its_integration(
    pg_engine: AsyncEngine, make_integration: MakeIntegration
) -> None:
    repo = ToolShapesRepository()
    await make_integration(SERVER)
    await repo.record(None, TOOL, SCHEMA)
    await repo.record(SERVER, TOOL, {"type": "array"})
    mcp_shape = await repo.get_shape(SERVER, TOOL)
    assert mcp_shape is not None
    assert mcp_shape.output_schema == {"type": "array"}

    async with pg_engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM integrations WHERE integration_id = :id"), {"id": SERVER}
        )

    assert await repo.get_shape(SERVER, TOOL) is None
    assert await repo.get_shape(None, TOOL) is not None
