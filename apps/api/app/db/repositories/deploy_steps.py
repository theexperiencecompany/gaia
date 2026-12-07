"""Repository for deploy_steps: which release steps have run to completion.

Keyed by the step's name. A row is written only once its step has finished, so a runner that
dies mid-step leaves none and the next release retries the step.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.release import DeployStepRow
from app.models.release_models import DeployStepDocument, DeployStepUpdate


class DeployStepsRepository(PostgresRepository[DeployStepDocument, DeployStepUpdate]):
    table = DeployStepRow
    document_model = DeployStepDocument
    update_model = DeployStepUpdate
    uses_object_id = False
    identity_field = "name"
    auto_stamp_timestamps = False

    async def applied_names(self) -> set[str]:
        """Return the names of every step that has run to completion."""
        return {str(name) for name in await self._scalars(select(DeployStepRow.name))}

    async def mark_applied(self, name: str) -> None:
        """Record that the step has run to completion; a step already recorded keeps its time."""
        await self._rowcount(
            pg_insert(DeployStepRow)
            .values(name=name, applied_at=datetime.now(UTC))
            .on_conflict_do_nothing()
        )


deploy_steps_repository = DeployStepsRepository()
