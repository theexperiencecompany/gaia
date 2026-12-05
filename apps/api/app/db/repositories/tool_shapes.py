"""Repository for the tool_output_shapes table: the observed output shape of each tool.

Keyed by the business (scope, tool_name) pair (UNIQUE); the row id never surfaces above this
boundary. scope is what keeps a private MCP server's shapes invisible to other users (see
ResolvedTool.shape_scope).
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

    async def get_shape(self, scope: str, tool_name: str) -> ToolOutputShapeDocument | None:
        """Return the shape last recorded for this tool in this scope, or None."""
        return await self._find_one(
            ToolOutputShapeRow.scope == scope, ToolOutputShapeRow.tool_name == tool_name
        )

    async def record(self, scope: str, tool_name: str, output_schema: dict[str, object]) -> None:
        """Store the merged schema for one more observation of the tool.

        One INSERT ... ON CONFLICT (scope, tool_name) DO UPDATE: two first observations of one
        scoped tool both land on the one row, so call_count never splits.
        """
        seen = {"output_schema": output_schema, "last_seen": datetime.now(UTC)}
        statement = pg_insert(ToolOutputShapeRow).values(
            id=new_object_id(), scope=scope, tool_name=tool_name, call_count=1, **seen
        )
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[ToolOutputShapeRow.scope, ToolOutputShapeRow.tool_name],
                set_={**seen, "call_count": ToolOutputShapeRow.call_count + 1},
            )
        )


tool_shapes_repository = ToolShapesRepository()
