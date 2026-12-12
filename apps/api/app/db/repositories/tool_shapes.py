"""Repository for the tool_output_shapes table: the observed output shape of each tool.

Keyed by the business (integration_id, tool_name) pair (UNIQUE, NULLs equal); the row id never
surfaces above this boundary. A NULL integration_id is a catalog tool's shape, shared by every
user; an MCP tool's shape is kept under its integration, so a private server's shapes stay
invisible to other users (see ResolvedTool.mcp_integration_id).
"""

from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.automation import ToolOutputShapeRow
from app.models.tool_shape_models import ToolOutputShapeDocument, ToolOutputShapeUpdate
from shared.py.ids import new_object_id


class ToolShapesRepository(PostgresRepository[ToolOutputShapeDocument, ToolOutputShapeUpdate]):
    table = ToolOutputShapeRow
    document_model = ToolOutputShapeDocument
    update_model = ToolOutputShapeUpdate
    uses_object_id = True

    async def get_shape(
        self, integration_id: str | None, tool_name: str
    ) -> ToolOutputShapeDocument | None:
        """Return the shape last recorded for this tool under this integration, or None."""
        return await self._find_one(
            ToolOutputShapeRow.integration_id.is_not_distinct_from(integration_id),
            ToolOutputShapeRow.tool_name == tool_name,
        )

    async def record(
        self, integration_id: str | None, tool_name: str, output_schema: dict[str, object]
    ) -> None:
        """Store the merged schema for one more observation of the tool.

        One INSERT ... ON CONFLICT (integration_id, tool_name) DO UPDATE: two first observations
        of one tool both land on the one row, so call_count never splits.
        """
        # pragma: no mutate start — a naive stamp reads as local time and stores the same instant
        seen = {"output_schema": output_schema, "last_seen": datetime.now(UTC)}
        # pragma: no mutate end
        statement = pg_insert(ToolOutputShapeRow).values(
            id=new_object_id(),
            integration_id=integration_id,
            tool_name=tool_name,
            call_count=1,
            **seen,
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[ToolOutputShapeRow.integration_id, ToolOutputShapeRow.tool_name],
                set_={**seen, "call_count": ToolOutputShapeRow.call_count + 1},
            )
        )


tool_shapes_repository = ToolShapesRepository()
