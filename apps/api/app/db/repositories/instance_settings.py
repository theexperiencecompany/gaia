"""Repository for the instance_settings table: instance-wide key/value state.

One row per logical setting (key secrets holds the generated instance secret, key setup the
wizard progress, key composio_auth_configs the admin's Composio auth config ids), addressed by
its UNIQUE key and written as upserts. No cache: reads are rare and must observe the latest
committed value.
"""

from pydantic import JsonValue

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.identity import InstanceSettingRow
from app.models.runtime_models import InstanceSettingsDocument, InstanceSettingsUpdate


class InstanceSettingsRepository(
    PostgresRepository[InstanceSettingsDocument, InstanceSettingsUpdate]
):
    table = InstanceSettingRow
    document_model = InstanceSettingsDocument
    update_model = InstanceSettingsUpdate
    uses_object_id = True
    identity_field = "key"

    async def find_by_key(self, key: str) -> InstanceSettingsDocument | None:
        """Return the setting stored under key, or None."""
        return await self.get(key)

    async def set_value(self, key: str, value: dict[str, object]) -> None:
        """Insert or replace the value stored under key in one statement."""
        await self.upsert(key, InstanceSettingsUpdate(value=value))

    async def set_if_absent(self, key: str, value: dict[str, JsonValue]) -> bool:
        """Insert value only when key does not exist yet; True when this call stored it.

        INSERT ... ON CONFLICT DO NOTHING: a loser leaves the winner's value untouched, and
        the caller must re-read instead of assuming its own value was stored.
        """
        # pragma: no mutate start — key is the only unique column, so no other conflict can arise
        statement = (
            self._insert_statement(InstanceSettingsDocument(key=key, value=value))
            .on_conflict_do_nothing(index_elements=[InstanceSettingRow.key])
            .returning(*self._document_columns())
        )
        # pragma: no mutate end
        return await self._one(statement) is not None


instance_settings_repository = InstanceSettingsRepository()
