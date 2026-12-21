"""Repositories for the HIL tool caches: the destructiveness verdict and the read-only verdict per tool.

Each verdict is one row per business key (UNIQUE), upserted with INSERT ... ON CONFLICT DO UPDATE
so a re-classification overwrites the old verdict in place and racing classifications converge.
"""

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.automation import HilToolRiskRow, ToolReadOnlyVerdictRow
from app.models.hil_models import (
    HILToolRiskRecord,
    HILToolRiskUpdate,
    ToolReadOnlyVerdict,
    ToolReadOnlyVerdictUpdate,
)
from shared.py.ids import new_object_id


class HilToolRiskRepository(PostgresRepository[HILToolRiskRecord, HILToolRiskUpdate]):
    table = HilToolRiskRow
    document_model = HILToolRiskRecord
    update_model = HILToolRiskUpdate
    uses_object_id = True

    async def find_classification(
        self, key: str, description_hash: str
    ) -> HILToolRiskRecord | None:
        """Return the stored verdict for this exact tool+description, or None.

        key is hil_tool_key: the bare name, or mcp:<integration_id>:<server_name>.
        """
        return await self._find_one(
            HilToolRiskRow.tool_name == key, HilToolRiskRow.description_hash == description_hash
        )

    async def upsert_classification(self, record: HILToolRiskRecord) -> None:
        """Store (or refresh) the verdict, keyed by tool+description."""
        values = record.model_dump(exclude={"id"})
        statement = pg_insert(HilToolRiskRow).values(id=new_object_id(), **values)
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[HilToolRiskRow.tool_name, HilToolRiskRow.description_hash],
                set_=values,
            )
        )


class ToolReadOnlyVerdictRepository(
    PostgresRepository[ToolReadOnlyVerdict, ToolReadOnlyVerdictUpdate]
):
    table = ToolReadOnlyVerdictRow
    document_model = ToolReadOnlyVerdict
    update_model = ToolReadOnlyVerdictUpdate
    uses_object_id = True

    async def find_verdict(self, tool_hash: str, classifier: str) -> ToolReadOnlyVerdict | None:
        """Return the verdict this classifier gave this exact name, description and schema, or None."""
        return await self._find_one(
            ToolReadOnlyVerdictRow.tool_hash == tool_hash,
            ToolReadOnlyVerdictRow.classifier == classifier,
        )

    async def upsert_verdict(self, verdict: ToolReadOnlyVerdict) -> None:
        """Store the verdict on its tool and classifier; concurrent classifications converge."""
        values = verdict.model_dump(exclude={"id"})
        statement = pg_insert(ToolReadOnlyVerdictRow).values(id=new_object_id(), **values)
        await self._rowcount(
            statement.on_conflict_do_update(
                index_elements=[
                    ToolReadOnlyVerdictRow.tool_hash,
                    ToolReadOnlyVerdictRow.classifier,
                ],
                set_=values,
            )
        )


hil_tool_risk_repository = HilToolRiskRepository()
tool_read_only_verdict_repository = ToolReadOnlyVerdictRepository()
