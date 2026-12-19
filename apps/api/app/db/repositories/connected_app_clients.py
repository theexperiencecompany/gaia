"""Repository for connected_app_clients: the apps that registered (DCR) or whose metadata documents we cached (CIMD)."""

from datetime import datetime

from sqlalchemy import delete, exists
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.connected_app_grants import GRANT_IS_ACTIVE
from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.connected_apps import ConnectedAppClientRow, ConnectedAppGrantRow
from app.models.connected_app_models import ConnectedAppClientDocument, ConnectedAppClientUpdate


class ConnectedAppClientsRepository(
    PostgresRepository[ConnectedAppClientDocument, ConnectedAppClientUpdate]
):
    table = ConnectedAppClientRow
    document_model = ConnectedAppClientDocument
    update_model = ConnectedAppClientUpdate
    uses_object_id = False
    identity_field = "client_id"

    async def store(self, client: ConnectedAppClientDocument) -> ConnectedAppClientDocument:
        """Insert the app, or refresh its metadata, secret hash and refresh time; client_id_issued_at stays the first."""
        values = self._insert_values(client)
        insertion = pg_insert(ConnectedAppClientRow).values(values)
        statement = insertion.on_conflict_do_update(
            index_elements=[ConnectedAppClientRow.client_id],
            set_={
                "client_metadata": insertion.excluded.client_metadata,
                "client_secret_hash": insertion.excluded.client_secret_hash,
                "refreshed_at": insertion.excluded.refreshed_at,
            },
        ).returning(*self._document_columns())
        stored = await self._one(statement)
        if stored is None:
            raise RuntimeError("connected_app_clients upsert returned no row")
        return stored

    async def is_fresh(self, client_id: str, fresh_after: datetime) -> bool:
        return await self._exists(
            ConnectedAppClientRow.client_id == client_id,
            ConnectedAppClientRow.refreshed_at > fresh_after,
        )

    async def prune_unused(self, refreshed_before: datetime) -> list[str]:
        """Delete apps with no active grant last registered or fetched before refreshed_before; returns their ids."""
        active_grant = exists().where(
            ConnectedAppGrantRow.client_id == ConnectedAppClientRow.client_id, GRANT_IS_ACTIVE
        )
        pruned = await self._scalars(
            delete(ConnectedAppClientRow)
            .where(ConnectedAppClientRow.refreshed_at < refreshed_before, ~active_grant)
            .returning(ConnectedAppClientRow.client_id)
        )
        return [str(client_id) for client_id in pruned]


connected_app_client_repository = ConnectedAppClientsRepository()
