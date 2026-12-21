"""PendingPlatformRegistrationsRepository on real Postgres.

The registry of Photon numbers registered but not yet linked. The UNIQUE (platform,
platform_user_id) is what stops two accounts from claiming the same number.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.pending_platform_registrations import (
    PendingPlatformRegistrationsRepository,
)

NOW = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)


#: The user ids the tests register under, each a real users row.
USERS = {
    name: f"{n:024x}" for n, name in enumerate(("u1", "u2", "newer", "oldest", "fresh", "other"), 1)
}

pytestmark = pytest.mark.usefixtures("pg_engine")


@pytest.fixture
async def repo(make_user: MakeUser) -> PendingPlatformRegistrationsRepository:
    for user_id in USERS.values():
        await make_user(user_id)
    return PendingPlatformRegistrationsRepository()


async def _rows(engine: AsyncEngine, user_id: str) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        result = await connection.execute(
            text(
                "SELECT platform, platform_user_id FROM pending_platform_registrations"
                " WHERE user_id = :user_id"
            ),
            {"user_id": user_id},
        )
        return [tuple(row) for row in result.fetchall()]


class TestPendingPlatformRegistrationsRepository:
    async def test_record_then_get_for_user(self, repo):
        assert await repo.get_for_user(USERS["u1"], "imessage") is None

        recorded = await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        assert recorded is not None
        found = await repo.get_for_user(USERS["u1"], "imessage")
        assert found is not None
        assert found.platform_user_id == "+15550000001"
        assert found.created_at == NOW
        assert await repo.get_for_user(USERS["u1"], "discord") is None
        assert await repo.get_for_user(USERS["u2"], "imessage") is None

    async def test_record_stores_the_platform_and_handle(self, repo, pg_engine):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        assert await _rows(pg_engine, USERS["u1"]) == [("imessage", "+15550000001")]

    async def test_record_replaces_the_users_previous_number(self, repo, pg_engine):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000002",
            created_at=NOW + timedelta(minutes=5),
        )

        assert await _rows(pg_engine, USERS["u1"]) == [("imessage", "+15550000002")]
        found = await repo.get_for_user(USERS["u1"], "imessage")
        assert found is not None
        assert found.platform_user_id == "+15550000002"

    async def test_recording_a_number_on_one_platform_keeps_the_users_number_on_another(
        self, repo, pg_engine
    ):
        await repo.record(
            user_id=USERS["u1"], platform="imessage", platform_user_id="+1", created_at=NOW
        )
        await repo.record(
            user_id=USERS["u1"], platform="discord", platform_user_id="+2", created_at=NOW
        )

        assert sorted(await _rows(pg_engine, USERS["u1"])) == [
            ("discord", "+2"),
            ("imessage", "+1"),
        ]

    async def test_a_number_pending_on_another_account_is_refused(self, repo):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        refused = await repo.record(
            user_id=USERS["u2"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        assert refused is None
        assert await repo.get_for_user(USERS["u2"], "imessage") is None
        held = await repo.get_for_user(USERS["u1"], "imessage")
        assert held is not None and held.created_at == NOW

    async def test_find_older_than_returns_expired_records_of_that_platform_oldest_first(
        self, repo
    ):
        # Inserted newest-first so insertion order cannot pass for sorted order.
        await repo.record(
            user_id=USERS["newer"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW - timedelta(days=2),
        )
        await repo.record(
            user_id=USERS["oldest"],
            platform="imessage",
            platform_user_id="+15550000002",
            created_at=NOW - timedelta(days=9),
        )
        await repo.record(
            user_id=USERS["fresh"],
            platform="imessage",
            platform_user_id="+15550000003",
            created_at=NOW,
        )
        await repo.record(
            user_id=USERS["other"],
            platform="discord",
            platform_user_id="+15550000004",
            created_at=NOW - timedelta(days=2),
        )

        expired = await repo.find_older_than("imessage", NOW - timedelta(days=1))

        # Oldest first: a partially-drained sweep releases the longest-held seats.
        assert [record.user_id for record in expired] == [USERS["oldest"], USERS["newer"]]

    async def test_a_record_exactly_at_the_cutoff_is_not_yet_expired(self, repo):
        await repo.record(
            user_id=USERS["u1"], platform="imessage", platform_user_id="+1", created_at=NOW
        )

        assert await repo.find_older_than("imessage", NOW) == []

    async def test_delete_for_user_leaves_the_users_other_platforms(self, repo):
        for platform in ("imessage", "discord"):
            await repo.record(
                user_id=USERS["u1"], platform=platform, platform_user_id="+1", created_at=NOW
            )

        assert await repo.delete_for_user(USERS["u1"], "imessage") == 1

        assert await repo.get_for_user(USERS["u1"], "discord") is not None

    async def test_delete_by_platform_user_id_takes_only_that_platforms_handle(self, repo):
        await repo.record(
            user_id=USERS["u1"], platform="imessage", platform_user_id="+1", created_at=NOW
        )
        await repo.record(
            user_id=USERS["u2"], platform="discord", platform_user_id="+1", created_at=NOW
        )
        await repo.record(
            user_id=USERS["other"], platform="imessage", platform_user_id="+2", created_at=NOW
        )

        assert await repo.delete_by_platform_user_id("imessage", "+1") == 1

        assert await repo.get_for_user(USERS["u2"], "discord") is not None
        assert await repo.get_for_user(USERS["other"], "imessage") is not None

    async def test_delete_for_user_removes_only_that_users_platform_record(self, repo):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )
        await repo.record(
            user_id=USERS["u2"],
            platform="imessage",
            platform_user_id="+15550000002",
            created_at=NOW,
        )

        deleted = await repo.delete_for_user(USERS["u1"], "imessage")

        assert deleted == 1
        assert await repo.get_for_user(USERS["u1"], "imessage") is None
        assert await repo.get_for_user(USERS["u2"], "imessage") is not None

    async def test_delete_by_platform_user_id(self, repo):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        deleted = await repo.delete_by_platform_user_id("imessage", "+15550000001")

        assert deleted == 1
        assert await repo.get_for_user(USERS["u1"], "imessage") is None
        assert await repo.delete_by_platform_user_id("imessage", "+15550000001") == 0

    async def test_a_refused_number_keeps_the_users_earlier_registration(self, repo):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )
        await repo.record(
            user_id=USERS["u2"],
            platform="imessage",
            platform_user_id="+15550000002",
            created_at=NOW,
        )

        refused = await repo.record(
            user_id=USERS["u2"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )

        assert refused is None
        kept = await repo.get_for_user(USERS["u2"], "imessage")
        assert kept is not None and kept.platform_user_id == "+15550000002"

    async def test_rerecording_the_same_number_restarts_its_clock(self, repo):
        await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=NOW,
        )
        later = NOW + timedelta(hours=1)

        recorded = await repo.record(
            user_id=USERS["u1"],
            platform="imessage",
            platform_user_id="+15550000001",
            created_at=later,
        )

        assert recorded is not None and recorded.created_at == later
