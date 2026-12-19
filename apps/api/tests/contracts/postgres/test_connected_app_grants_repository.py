"""ConnectedAppGrantsRepository on real Postgres: one active grant per user and app, revoked once."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.connected_app_grants import ConnectedAppGrantsRepository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.users import UserRepository
from app.db.unit_of_work import unit_of_work
from app.models.connected_app_models import (
    ConnectedAppGrantDocument,
    ConnectedAppGrantStatus,
    ConnectedAppRevokeReason,
    ConnectedAppScope,
)

USER = "6812f0b3c9a14e2b7d5a91cc"
OTHER = "6812f0b3c9a14e2b7d5a91cd"
APP = "https://claude.ai/oauth/client-metadata.json"
SECOND_APP = "5b1f0c1e-2d4a-4c8e-9b7a-3f6d2e1a0c9b"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=90)

pytestmark = pytest.mark.usefixtures("pg_engine")


async def _await_lock_wait(engine: AsyncEngine) -> None:
    """Return once some other session of this database is blocked on a lock."""
    for _ in range(200):
        async with engine.connect() as connection:
            waiting = (
                await connection.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar()
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no session ever waited on a lock")


@pytest.fixture
async def repo(make_user: MakeUser) -> ConnectedAppGrantsRepository:
    for user in (USER, OTHER):
        await make_user(user)
    return ConnectedAppGrantsRepository()


def _grant(
    user_id: str = USER, client_id: str = APP, last_seen_at: datetime = NOW
) -> ConnectedAppGrantDocument:
    return ConnectedAppGrantDocument(
        user_id=user_id,
        client_id=client_id,
        scopes=[ConnectedAppScope.READ],
        last_seen_at=last_seen_at,
    )


async def _revoke(repo: ConnectedAppGrantsRepository, user_id: str = USER) -> list[str]:
    revoked = await repo.revoke_seen_since(
        user_id, seen_since=CUTOFF, reason=ConnectedAppRevokeReason.MEMBER_REMOVED, at=NOW
    )
    return [grant.id for grant in revoked]


class TestConnectedAppGrantsRepository:
    async def test_a_grant_is_stored_and_read_back_whole(self, repo):
        created = await repo.create(_grant())

        stored = await repo.get(created.id, user_id=USER)

        assert stored == created
        assert stored.status is ConnectedAppGrantStatus.ACTIVE
        assert (stored.revoked_at, stored.revoke_reason) == (None, None)

    async def test_a_second_active_grant_to_one_app_is_refused(self, repo):
        await repo.create(_grant())

        with pytest.raises(AlreadyExistsError):
            await repo.create(_grant())

    async def test_another_app_or_user_may_hold_its_own_active_grant(self, repo):
        await repo.create(_grant())

        await repo.create(_grant(client_id=SECOND_APP))
        await repo.create(_grant(user_id=OTHER))

        assert await repo.count_for_user(USER) == 2

    async def test_revoking_ends_only_the_users_grants_seen_since_the_cutoff(self, repo):
        recent = await repo.create(_grant())
        idle = await repo.create(_grant(client_id=SECOND_APP, last_seen_at=CUTOFF - timedelta(1)))
        others = await repo.create(_grant(user_id=OTHER))

        assert await _revoke(repo) == [recent.id]

        ended = await repo.get(recent.id, user_id=USER)
        assert (ended.status, ended.revoked_at, ended.revoke_reason) == (
            ConnectedAppGrantStatus.REVOKED,
            NOW,
            ConnectedAppRevokeReason.MEMBER_REMOVED,
        )
        assert (await repo.get(idle.id, user_id=USER)).status is ConnectedAppGrantStatus.ACTIVE
        assert (await repo.get(others.id, user_id=OTHER)).status is ConnectedAppGrantStatus.ACTIVE

    async def test_a_grant_last_seen_exactly_at_the_cutoff_is_still_live(self, repo):
        at_cutoff = await repo.create(_grant(last_seen_at=CUTOFF))

        assert await _revoke(repo) == [at_cutoff.id]

    async def test_a_revoked_grant_is_not_revoked_again(self, repo):
        await repo.create(_grant())
        await _revoke(repo)

        assert await _revoke(repo) == []

    async def test_after_a_revoke_the_app_can_be_granted_again(self, repo):
        await repo.create(_grant())
        await _revoke(repo)

        await repo.create(_grant())

        assert await repo.count_for_user(USER) == 2

    async def test_revoking_runs_more_than_five_times_on_one_connection(self, repo, pg_engine):
        """Regression: a bound status parameter stopped matching the partial index under a generic plan."""
        for _ in range(7):
            await repo.create(_grant())
            assert len(await _revoke(repo)) == 1

    async def test_a_revoked_row_without_its_reason_is_refused(self, repo, pg_engine):
        created = await repo.create(_grant())

        with pytest.raises(Exception, match="revocation_recorded"):
            async with pg_engine.begin() as connection:
                await connection.execute(
                    text("UPDATE connected_app_grants SET status = 'revoked' WHERE id = :id"),
                    {"id": created.id},
                )


class TestConsentUpsert:
    async def test_a_first_consent_inserts_the_grant(self, repo):
        stored, inserted = await repo.upsert_active(_grant())

        assert inserted
        assert await repo.get(stored.id, user_id=USER) == stored

    async def test_consenting_again_widens_the_active_grant_in_place(self, repo):
        first, _ = await repo.upsert_active(_grant())
        later = NOW + timedelta(hours=1)
        wider = _grant(last_seen_at=later).model_copy(
            update={"scopes": [ConnectedAppScope.READ, ConnectedAppScope.WRITE]}
        )

        stored, inserted = await repo.upsert_active(wider)

        assert not inserted
        assert stored.id == first.id
        assert (stored.scopes, stored.last_seen_at) == (wider.scopes, later)

    @pytest.mark.regression
    async def test_two_first_consents_at_once_keep_both_consents_scopes(self, repo, pg_engine):
        inserted = asyncio.Event()
        release = asyncio.Event()

        @unit_of_work
        async def write_consent() -> None:
            await repo.upsert_active(
                _grant().model_copy(
                    update={"scopes": [ConnectedAppScope.READ, ConnectedAppScope.WRITE]}
                )
            )
            inserted.set()
            await release.wait()

        holder = asyncio.create_task(write_consent())
        await inserted.wait()
        read_consent = asyncio.create_task(repo.upsert_active(_grant()))
        await _await_lock_wait(pg_engine)
        release.set()
        await holder
        stored, _ = await read_consent

        assert stored.scopes == [ConnectedAppScope.READ, ConnectedAppScope.WRITE]

    async def test_widened_scopes_come_back_sorted_whatever_plan_postgres_picks(
        self, repo, database_setting
    ):
        await database_setting("enable_sort", "off")
        await repo.upsert_active(_grant())

        stored, _ = await repo.upsert_active(
            _grant().model_copy(
                update={"scopes": [ConnectedAppScope.READ, ConnectedAppScope.WRITE]}
            )
        )

        assert stored.scopes == [ConnectedAppScope.READ, ConnectedAppScope.WRITE]

    async def test_consenting_after_a_revoke_inserts_a_new_grant(self, repo):
        first, _ = await repo.upsert_active(_grant())
        await _revoke(repo)

        stored, inserted = await repo.upsert_active(_grant())

        assert inserted
        assert stored.id != first.id

    async def test_consent_runs_more_than_five_times_on_one_connection(self, repo):
        """Regression: a bound status in the conflict target stopped matching the partial index."""
        for _ in range(7):
            _, inserted = await repo.upsert_active(_grant())
            assert inserted
            assert len(await _revoke(repo)) == 1


class TestLiveReads:
    async def test_live_grants_are_the_users_active_ones_seen_since_the_cutoff(self, repo):
        recent = await repo.create(_grant())
        await repo.create(_grant(client_id=SECOND_APP, last_seen_at=CUTOFF - timedelta(1)))
        await repo.create(_grant(user_id=OTHER))

        live = await repo.live_for_user(USER, seen_since=CUTOFF)

        assert [grant.id for grant in live] == [recent.id]

    async def test_an_idle_grant_is_revoked_as_idle_and_a_live_one_is_kept(self, repo):
        idle = await repo.create(_grant(last_seen_at=CUTOFF - timedelta(1)))
        live = await repo.create(_grant(client_id=SECOND_APP))

        assert (await repo.revoke_if_idle(idle.id, seen_before=CUTOFF, at=NOW)).revoke_reason is (
            ConnectedAppRevokeReason.IDLE
        )
        assert await repo.revoke_if_idle(live.id, seen_before=CUTOFF, at=NOW) is None

    async def test_a_touch_moves_last_use(self, repo):
        grant = await repo.create(_grant(last_seen_at=CUTOFF - timedelta(1)))

        await repo.touch(grant.id, NOW)

        assert (await repo.get(grant.id, user_id=USER)).last_seen_at == NOW

    async def test_a_touch_moves_only_that_grants_last_use(self, repo):
        touched = await repo.create(_grant(last_seen_at=CUTOFF))
        other = await repo.create(_grant(client_id=SECOND_APP, last_seen_at=CUTOFF))

        await repo.touch(touched.id, NOW)

        assert (await repo.get(other.id, user_id=USER)).last_seen_at == CUTOFF

    async def test_a_grant_seen_exactly_at_the_cutoff_is_listed_live(self, repo):
        at_cutoff = await repo.create(_grant(last_seen_at=CUTOFF))

        live = await repo.live_for_user(USER, seen_since=CUTOFF)

        assert [grant.id for grant in live] == [at_cutoff.id]

    async def test_live_grants_are_listed_newest_first(self, repo):
        older = await repo.create(
            _grant(client_id=SECOND_APP).model_copy(update={"created_at": NOW - timedelta(2)})
        )
        newer = await repo.create(_grant().model_copy(update={"created_at": NOW - timedelta(1)}))

        live = await repo.live_for_user(USER, seen_since=CUTOFF)

        assert [grant.id for grant in live] == [newer.id, older.id]

    async def test_a_live_read_for_one_grant_or_one_app_returns_only_it(self, repo):
        first = await repo.create(_grant())
        second = await repo.create(_grant(client_id=SECOND_APP))

        by_grant = await repo.live_for_user(USER, seen_since=CUTOFF, grant_id=first.id)
        by_app = await repo.live_for_user(USER, seen_since=CUTOFF, client_id=SECOND_APP)

        assert [grant.id for grant in by_grant] == [first.id]
        assert [grant.id for grant in by_app] == [second.id]

    async def test_revoking_one_idle_grant_leaves_the_users_other_idle_grant(self, repo):
        idle = await repo.create(_grant(last_seen_at=CUTOFF - timedelta(1)))
        other = await repo.create(_grant(client_id=SECOND_APP, last_seen_at=CUTOFF - timedelta(1)))

        assert (await repo.revoke_if_idle(idle.id, seen_before=CUTOFF, at=NOW)).id == idle.id
        assert (await repo.get(other.id, user_id=USER)).status is ConnectedAppGrantStatus.ACTIVE

    async def test_a_grant_seen_exactly_at_the_idle_cutoff_is_not_idle(self, repo):
        at_cutoff = await repo.create(_grant(last_seen_at=CUTOFF))

        assert await repo.revoke_if_idle(at_cutoff.id, seen_before=CUTOFF, at=NOW) is None

    async def test_a_replay_ends_only_the_grant_it_names(self, repo):
        replayed = await repo.create(_grant())
        other = await repo.create(_grant(client_id=SECOND_APP))

        ended = await repo.revoke_on_replay(replayed.id, at=NOW)

        assert (ended.id, ended.revoke_reason) == (
            replayed.id,
            ConnectedAppRevokeReason.REFRESH_REUSE,
        )
        assert (await repo.get(other.id, user_id=USER)).status is ConnectedAppGrantStatus.ACTIVE


class TestErasure:
    async def test_deleting_the_user_deletes_their_grants(self, repo):
        await repo.create(_grant())
        users = UserRepository()

        counted = await users.count_rows_deleted_with(USER)
        await users.delete(USER)

        assert counted["connected_app_grants"] == 1
        assert await repo.count_for_user(USER) == 0
