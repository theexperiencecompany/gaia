"""Repository for the usage_snapshots table: a user's feature usage against their plan, hourly.

A write merges into the user's row for the current hour (snapshot_date in [hour, hour + 1h)) or
creates it, keeping the row count from exploding. Rows expire after 90 days (app/db/retention.py).
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import update as sql_update

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.usage import UsageSnapshotRow
from app.db.unit_of_work import unit_of_work
from app.models.usage_models import UsageSnapshotUpdate, UserUsageSnapshot


class UsageSnapshotsRepository(
    UserScopedPostgresRepository[UserUsageSnapshot, UsageSnapshotUpdate]
):
    table = UsageSnapshotRow
    document_model = UserUsageSnapshot
    update_model = UsageSnapshotUpdate
    uses_object_id = True

    async def upsert_hourly(self, snapshot: UserUsageSnapshot) -> str:
        """Merge usage into the user's current-hour snapshot, or insert a new one; returns the snapshot id."""
        current_hour = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        async with unit_of_work():
            merged = await self._scalars(
                sql_update(UsageSnapshotRow)
                .where(
                    UsageSnapshotRow.user_id == snapshot.user_id,
                    UsageSnapshotRow.snapshot_date >= current_hour,
                    UsageSnapshotRow.snapshot_date < current_hour + timedelta(hours=1),
                )
                .values(
                    plan_type=snapshot.plan_type,
                    features=[feature.model_dump(mode="json") for feature in snapshot.features],
                    updated_at=datetime.now(UTC),
                )
                .returning(UsageSnapshotRow.id)
            )
            if merged:
                return str(merged[0])
            snapshot.snapshot_date = current_hour
            created = await self.create(snapshot)
        return created.id

    async def history_for_user(self, user_id: str, *, since: datetime) -> list[UserUsageSnapshot]:
        """Return a user's snapshots created since since, newest first."""
        return await self._find(
            UsageSnapshotRow.user_id == user_id,
            UsageSnapshotRow.created_at >= since,
            sort=[("created_at", DESCENDING)],
        )

    async def delete_all_for_user(self, user_id: str) -> int:
        """Drop every snapshot of one user; returns the count.

        The local usage seed's way to start from a clean history; nothing in the product calls it.
        """
        return await self._delete_where(UsageSnapshotRow.user_id == user_id)


usage_snapshot_repository = UsageSnapshotsRepository()
