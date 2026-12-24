"""UserIntegrationsRepository on real Postgres: one record per user and integration, its accounts as rows."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

from langchain_core.runnables import RunnableConfig
import pytest
from sqlalchemy import text, update as sql_update
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.connector_factories import approval_of, make_connector_spec
from tests.contracts.postgres.conftest import MakeUser
from tests.integration_account_factories import EXPIRED_AT

from app.agents.tools.integration_account_tools import rename_integration_account
from app.constants.db import USER_INTEGRATION_ACCOUNTS_LOCK_CLASS
from app.constants.integrations import IntegrationStatus, ReadIssue
from app.db.repositories.errors import RepositoryError
from app.db.repositories.user_integrations import ConnectTransition, UserIntegrationsRepository
from app.db.tables.integrations import UserIntegrationRow
from app.db.unit_of_work import unit_of_work
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument

# The rename tool reports analytics, whose user id must be an ObjectId.
OWNER_ID = "6812f0b3c9a14e2b7d5a91cc"
U = "6812f0b3c9a14e2b7d5a9101"
V = "6812f0b3c9a14e2b7d5a9102"
OTHER = "6812f0b3c9a14e2b7d5a9103"
STRANGER = "6812f0b3c9a14e2b7d5a9104"
INTRUDER = "6812f0b3c9a14e2b7d5a9105"


@pytest.fixture
async def repo(make_user: MakeUser) -> UserIntegrationsRepository:
    for user_id in (OWNER_ID, U, V, OTHER, STRANGER):
        await make_user(user_id)
    return UserIntegrationsRepository()


def _ui(user_id: str, integration_id: str, **overrides: object) -> UserIntegrationDocument:
    data: dict[str, object] = {
        "user_id": user_id,
        "integration_id": integration_id,
        "status": "created",
        "created_at": datetime.now(UTC),
    }
    data.update(overrides)
    return UserIntegrationDocument.model_validate(data)


class TestUserIntegrationsRepository:
    async def test_create_get_and_exists(self, repo):
        await repo.create(_ui(U, "slack", status="connected"))
        got = await repo.get_for_user(U, "slack")
        assert got is not None and got.status == "connected"
        assert await repo.exists(U, "slack") is True
        assert await repo.exists(U, "github") is False

    async def test_scoped_to_user(self, repo):
        await repo.create(_ui(OWNER_ID, "slack"))
        assert await repo.get_for_user(INTRUDER, "slack") is None
        assert await repo.exists(INTRUDER, "slack") is False

    async def test_list_newest_first(self, repo):
        await repo.create(_ui(U, "notion", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await repo.create(_ui(U, "slack", created_at=datetime(2026, 2, 1, tzinfo=UTC)))
        await repo.create(_ui(OTHER, "gmail"))

        listed = await repo.list_for_user_newest_first(U)
        assert [d.integration_id for d in listed] == ["slack", "notion"]  # created_at desc

    async def test_users_keeping_a_connector_are_the_others_who_approved_it(self, repo):
        approved = approval_of(make_connector_spec("rest"), publisher_id=OWNER_ID)
        await repo.set_approved_connector(OWNER_ID, "slack", approved)
        await repo.create(_ui(U, "slack", status="connected"))
        await repo.set_approved_connector(U, "slack", approved)
        await repo.create(_ui(V, "slack"))
        await repo.set_approved_connector(OTHER, "notion", approved)

        kept = await repo.get_for_user(U, "slack")
        assert kept is not None
        assert (kept.status, kept.approved_connector) == ("connected", approved)
        assert await repo.user_ids_keeping_connector("slack", OWNER_ID) == [U]

    async def test_delete_for_user_is_scoped(self, repo):
        await repo.create(_ui(U, "slack"))
        assert await repo.delete_for_user(OTHER, "slack") is False
        assert await repo.delete_for_user(U, "slack") is True
        assert await repo.exists(U, "slack") is False

    async def test_connected_at_roundtrips(self, repo):
        when = datetime.now(UTC) - timedelta(hours=1)
        await repo.create(_ui(U, "gmail", status="connected", connected_at=when))
        got = await repo.get_for_user(U, "gmail")
        assert got is not None and got.connected_at is not None

    async def test_is_expired_separates_a_dead_connection_from_one_never_made(self, repo):
        # The whole point of the pair: "not connected" is not one state. Only the
        # stored record tells a grant that died from one that was never granted.
        await repo.create(_ui(U, "gmail", status="expired"))
        await repo.create(_ui(U, "slack", status="created"))
        await repo.create(_ui(U, "notion", status="connected"))

        assert await repo.is_expired(U, "gmail") is True
        assert await repo.is_expired(U, "slack") is False
        assert await repo.is_expired(U, "notion") is False
        assert await repo.is_expired(U, "never_added") is False

        assert await repo.is_connected(U, "gmail") is False
        assert await repo.is_connected(U, "notion") is True

    async def test_is_expired_is_scoped_to_the_user(self, repo):
        await repo.create(_ui(OWNER_ID, "gmail", status="expired"))
        assert await repo.is_expired(INTRUDER, "gmail") is False


class TestMarkConnected:
    """A CONNECTED write reports whether it connected the record, and whether it had been before."""

    async def test_callbacks_with_no_record_at_all_produce_one_connect(self, repo):
        transitions = await asyncio.gather(*(repo.mark_connected(U, "slack") for _ in range(6)))

        # The losers find the record the winner connected, so theirs is a re-auth of it.
        assert sorted(transitions) == [ConnectTransition(False, True)] * 5 + [
            ConnectTransition(True, False)
        ]
        stored = await repo.get_for_user(U, "slack")
        assert stored is not None and stored.status == IntegrationStatus.CONNECTED

    async def test_callbacks_on_a_created_record_produce_one_connect(self, repo):
        await repo.create(_ui(U, "slack"))

        transitions = await asyncio.gather(*(repo.mark_connected(U, "slack") for _ in range(6)))

        assert [t.newly_connected for t in transitions].count(True) == 1

    async def test_a_later_connect_reports_a_reconnection_not_a_new_one(self, repo):
        await repo.mark_connected(U, "slack")
        await repo.set_status(
            U, "slack", status=IntegrationStatus.EXPIRED, expired_reason="revoked"
        )

        assert await repo.mark_connected(U, "slack") == ConnectTransition(True, True)

    async def test_a_connected_record_is_a_reauth_and_left_as_it_was(self, repo, pg_engine):
        await repo.mark_connected(U, "slack")
        await repo.create(_ui(V, "slack", status="connected"))
        before = await repo.get_for_user(U, "slack")
        other_before = await repo.get_for_user(V, "slack")

        assert await repo.mark_connected(U, "slack") == ConnectTransition(False, True)
        # Left as it was, save the verification stamp the re-auth refreshes so
        # a concurrent verifier's conditional write loses instead of expiring it.
        after = await repo.get_for_user(U, "slack")
        assert after is not None and before is not None
        assert after.last_verified_at is not None
        assert before.last_verified_at is not None
        assert after.last_verified_at > before.last_verified_at
        assert after.model_copy(update={"last_verified_at": before.last_verified_at}) == before
        # The stamp is scoped to this user's record alone (raw SQL bypasses
        # the per-user read cache, which would mask an unscoped stamp).
        assert await repo.get_for_user(V, "slack") == other_before
        async with pg_engine.connect() as connection:
            stamped = (
                await connection.execute(
                    text(
                        "SELECT last_verified_at FROM user_integrations "
                        "WHERE user_id = :user AND integration_id = 'slack'"
                    ),
                    {"user": V},
                )
            ).scalar_one()
        assert stamped is None

    async def test_the_connect_clears_the_expiry_and_stamps_the_record(self, repo):
        await repo.create(
            _ui(U, "slack", status="expired", expired_at=EXPIRED_AT, expired_reason="revoked")
        )
        started = datetime.now(UTC)

        await repo.mark_connected(U, "slack")

        stored = await repo.get_for_user(U, "slack")
        assert stored is not None
        assert (stored.status, stored.expired_at, stored.expired_reason) == (
            IntegrationStatus.CONNECTED,
            None,
            None,
        )
        assert stored.connected_at is not None and stored.connected_at >= started

    async def test_a_first_connect_is_seen_by_the_next_list(self, repo):
        assert await repo.list_for_user(U) == []

        await repo.mark_connected(U, "slack")

        assert [d.integration_id for d in await repo.list_for_user(U)] == ["slack"]


class TestSetStatusStamps:
    """The expiry stamps every downstream reader branches on; the service layer's tests use a fake repo, so this is the only proof of the real document shape."""

    async def test_expiring_stamps_when_and_why_the_grant_died(self, repo):
        await repo.create(_ui(U, "gmail", status="connected"))

        assert await repo.set_status(
            U, "gmail", status="expired", expired_reason="refresh_token_revoked"
        )

        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == "expired"
        assert doc.expired_reason == "refresh_token_revoked"
        assert doc.expired_at is not None

    async def test_reconnecting_clears_the_stamps_so_it_does_not_read_as_broken(self, repo):
        """A live record carrying a stale expired_at looks dead to anything that reads it."""
        await repo.create(_ui(U, "gmail", status="connected"))
        await repo.set_status(U, "gmail", status="expired", expired_reason="revoked")

        assert await repo.set_status(U, "gmail", status="connected")

        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == "connected"
        assert doc.expired_at is None
        assert doc.expired_reason is None
        assert doc.connected_at is not None

    async def test_racing_first_connects_upsert_one_record(self, repo, pg_engine):
        """An OAuth callback and a connection webhook can both land the first connect at once."""
        await asyncio.gather(*(repo.set_status(U, "gmail", status="connected") for _ in range(8)))

        async with pg_engine.connect() as connection:
            records = await connection.scalar(
                text(
                    "SELECT count(*) FROM user_integrations"
                    " WHERE user_id = :u AND integration_id = 'gmail'"
                ),
                {"u": U},
            )
        assert records == 1
        assert (await repo.get_for_user(U, "gmail")).status == "connected"

    async def test_saving_accounts_round_trips_them_with_their_primary(self, repo):
        await repo.create(_ui(U, "gmail", status="created"))
        accounts = [
            IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="work@acme.com"),
            IntegrationAccount(
                id="ca_2",
                connected_account_id="ca_2",
                label="me@gmail.com",
                identity={"email": "me@gmail.com"},
            ),
        ]

        saved = await repo.save_accounts(
            U, "gmail", accounts=accounts, primary_account_id="ca_2", status="connected"
        )

        stored = await repo.get_for_user(U, "gmail")
        assert stored == saved
        assert [a.connected_account_id for a in stored.accounts] == ["ca_1", "ca_2"]
        assert stored.accounts[1].identity == {"email": "me@gmail.com"}
        assert stored.primary_account_id == "ca_2"
        assert stored.status == "connected"
        assert stored.connected_at is not None

    async def test_saving_accounts_creates_the_record_when_the_callback_is_first(self, repo):
        saved = await repo.save_accounts(
            U,
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        assert saved.created_at is not None
        assert (await repo.get_for_user(U, "gmail")) is not None

    async def test_every_account_dead_stamps_the_expiry_and_a_revival_clears_it(self, repo):
        dead = IntegrationAccount(
            id="ca_1", connected_account_id="ca_1", label="a", expired_at=EXPIRED_AT
        )
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[dead],
            primary_account_id="ca_1",
            status="expired",
            expired_reason="revoked",
        )
        expired = await repo.get_for_user(U, "gmail")
        assert expired.expired_at is not None
        assert expired.expired_reason == "revoked"

        live = dead.model_copy(update={"expired_at": None, "expired_reason": None})
        await repo.save_accounts(
            U, "gmail", accounts=[live], primary_account_id="ca_1", status="connected"
        )

        revived = await repo.get_for_user(U, "gmail")
        assert revived.expired_at is None
        assert revived.expired_reason is None

    async def test_a_status_write_keeps_the_accounts(self, repo):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        await repo.set_status(U, "gmail", status="created")

        assert [a.connected_account_id for a in (await repo.get_for_user(U, "gmail")).accounts] == [
            "ca_1"
        ]

    async def test_it_is_scoped_to_the_owning_user(self, repo):
        await repo.create(_ui(OWNER_ID, "gmail", status="connected"))
        await repo.create(_ui(STRANGER, "gmail", status="connected"))

        await repo.set_status(OWNER_ID, "gmail", status="expired", expired_reason="revoked")

        assert (await repo.get_for_user(STRANGER, "gmail")).status == "connected"


class TestConcurrentAccountWrites:
    async def test_two_accounts_renamed_at_once_both_keep_their_names(self, repo):
        """Seen live: the agent renamed two accounts in parallel, both calls reported success, and one name was lost."""
        await repo.save_accounts(
            OWNER_ID,
            "gmail",
            accounts=[
                IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="work@acme.com"),
                IntegrationAccount(id="ca_2", connected_account_id="ca_2", label="me@gmail.com"),
            ],
            primary_account_id="ca_2",
            status="connected",
        )
        config: RunnableConfig = {"metadata": {"user_id": OWNER_ID}}

        results = await asyncio.gather(
            rename_integration_account.ainvoke(
                {"integration_id": "gmail", "account": "work@acme.com", "name": "Work"},
                config=config,
            ),
            rename_integration_account.ainvoke(
                {"integration_id": "gmail", "account": "me@gmail.com", "name": "Personal"},
                config=config,
            ),
        )

        assert results == ["Renamed work@acme.com to Work.", "Renamed me@gmail.com to Personal."]
        stored = await repo.get_for_user(OWNER_ID, "gmail")
        assert [(a.connected_account_id, a.nickname) for a in stored.accounts] == [
            ("ca_1", "Work"),
            ("ca_2", "Personal"),
        ]
        assert stored.primary_account_id == "ca_2"

    async def test_naming_an_account_touches_only_that_account(self, repo):
        await repo.save_accounts(
            OWNER_ID,
            "gmail",
            accounts=[
                IntegrationAccount(
                    id="ca_1", connected_account_id="ca_1", label="a", nickname="Old"
                ),
                IntegrationAccount(
                    id="ca_2", connected_account_id="ca_2", label="b", expired_at=EXPIRED_AT
                ),
            ],
            primary_account_id="ca_1",
            status="connected",
        )

        named = await repo.set_account_nickname(OWNER_ID, "gmail", "ca_2", "Side")

        assert named is not None
        assert [(a.nickname, a.status) for a in named.accounts] == [
            ("Old", "connected"),
            ("Side", "expired"),
        ]
        assert named == await repo.get_for_user(OWNER_ID, "gmail")

    async def test_naming_an_account_the_record_lacks_changes_nothing(self, repo):
        await repo.save_accounts(
            OWNER_ID,
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        assert await repo.set_account_nickname(OWNER_ID, "gmail", "ca_gone", "X") is None
        assert await repo.set_account_nickname(STRANGER, "gmail", "ca_1", "X") is None
        assert (await repo.get_for_user(OWNER_ID, "gmail")).accounts[0].nickname is None


class TestTheReadCache:
    """A read after any write sees the write, never the record cached before it.

    Account records are read on every tool call and trigger event, so they live in Redis.
    """

    @staticmethod
    def _account(account_id: str, **fields: object) -> IntegrationAccount:
        return IntegrationAccount.model_validate(
            {
                "id": account_id,
                "connected_account_id": f"composio_{account_id}",
                "label": f"{account_id}@acme.com",
                **fields,
            }
        )

    async def test_a_read_is_served_from_redis_once_cached(self, repo, pg_engine: AsyncEngine):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        first = await repo.get_for_user(U, "gmail")
        # Written behind the repository's back: only a cached read still sees the old record.
        async with pg_engine.begin() as connection:
            await connection.execute(
                text("UPDATE user_integrations SET status = 'expired' WHERE user_id = :u"),
                {"u": U},
            )

        assert (await repo.get_for_user(U, "gmail")) == first

    async def test_saving_accounts_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user(U, "gmail")
        await repo.list_for_user(U)

        await repo.save_accounts(
            U,
            "gmail",
            accounts=[self._account("acct_1"), self._account("acct_2")],
            primary_account_id="acct_2",
            status="connected",
        )

        stored = await repo.get_for_user(U, "gmail")
        assert [a.id for a in stored.accounts] == ["acct_1", "acct_2"]
        assert stored.primary_account_id == "acct_2"
        [listed] = await repo.list_for_user(U)
        assert listed.primary_account_id == "acct_2"

    async def test_a_page_of_the_list_is_cached_apart_from_the_whole_list(self, repo):
        for integration_id in ("github", "gmail", "notion"):
            await repo.save_accounts(
                U,
                integration_id,
                accounts=[self._account(f"acct_{integration_id}")],
                primary_account_id=f"acct_{integration_id}",
                status="connected",
            )
        by_name = [("integration_id", 1)]

        first_two = await repo.list_for_user(U, sort=by_name, limit=2)
        after_first = await repo.list_for_user(U, sort=by_name, skip=1)
        everything = await repo.list_for_user(U, sort=by_name)

        assert [d.integration_id for d in first_two] == ["github", "gmail"]
        assert [d.integration_id for d in after_first] == ["gmail", "notion"]
        assert [d.integration_id for d in everything] == ["github", "gmail", "notion"]

    async def test_naming_an_account_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user(U, "gmail")

        await repo.set_account_nickname(U, "gmail", "acct_1", "Work")

        assert (await repo.get_for_user(U, "gmail")).accounts[0].nickname == "Work"

    async def test_removing_the_record_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user(U, "gmail")

        await repo.delete_for_user(U, "gmail")

        assert await repo.get_for_user(U, "gmail") is None

    async def test_one_users_write_leaves_anothers_cached_record_alone(self, repo):
        for user in (U, V):
            await repo.save_accounts(
                user,
                "gmail",
                # An account id is GAIA-minted and unique across users.
                accounts=[self._account(f"acct_{user}")],
                primary_account_id=f"acct_{user}",
                status="connected",
            )
            await repo.get_for_user(user, "gmail")

        await repo.set_account_nickname(U, "gmail", f"acct_{U}", "Work")

        assert (await repo.get_for_user(V, "gmail")).accounts[0].nickname is None

    async def test_one_users_write_bumps_only_that_users_generation(self, repo, redis):
        for user in (U, V):
            await repo.save_accounts(
                user,
                "gmail",
                # An account id is GAIA-minted and unique across users.
                accounts=[self._account(f"acct_{user}")],
                primary_account_id=f"acct_{user}",
                status="connected",
            )
        before = {u: await redis.get(repo.cache_policy.generation_key(u)) for u in (U, V)}

        await repo.set_account_nickname(U, "gmail", f"acct_{U}", "Work")

        assert int(await redis.get(repo.cache_policy.generation_key(U))) == int(before[U]) + 1
        assert await redis.get(repo.cache_policy.generation_key(V)) == before[V]


def _acct(account_id: str) -> IntegrationAccount:
    return IntegrationAccount(id=account_id, connected_account_id=account_id, label=account_id)


async def _save(
    repo: UserIntegrationsRepository, user_id: str, integration_id: str, *account_ids: str
) -> UserIntegrationDocument:
    return await repo.save_accounts(
        user_id,
        integration_id,
        accounts=[_acct(account_id) for account_id in account_ids],
        primary_account_id=account_ids[0],
        status=IntegrationStatus.CONNECTED,
    )


class TestAccountScoping:
    async def test_a_record_reads_only_its_own_accounts(self, repo):
        await _save(repo, U, "gmail", "ca_1")
        await _save(repo, U, "slack", "ca_2")
        await _save(repo, V, "gmail", "ca_3")

        assert [a.id for a in (await repo.get_for_user(U, "gmail")).accounts] == ["ca_1"]
        assert [a.id for a in (await repo.get_for_user(U, "slack")).accounts] == ["ca_2"]
        assert [a.id for a in (await repo.get_for_user(V, "gmail")).accounts] == ["ca_3"]

    async def test_replacing_one_records_accounts_leaves_the_users_other_records(self, repo):
        await _save(repo, U, "gmail", "ca_1")
        await _save(repo, U, "slack", "ca_2")

        await _save(repo, U, "gmail", "ca_9")

        assert [a.id for a in (await repo.get_for_user(U, "gmail")).accounts] == ["ca_9"]
        assert [a.id for a in (await repo.get_for_user(U, "slack")).accounts] == ["ca_2"]

    @pytest.mark.usefixtures("scans_in_heap_order")
    async def test_accounts_come_back_in_the_order_they_were_saved(self, repo):
        await _save(repo, U, "gmail", "ca_1", "ca_2", "ca_3")
        # Rewriting the first row moves it to the end of the table's storage.
        await repo.set_account_nickname(U, "gmail", "ca_1", "Moved")

        stored = await repo.get_for_user(U, "gmail")

        assert [a.id for a in stored.accounts] == ["ca_1", "ca_2", "ca_3"]


class TestCreateIfAbsent:
    async def test_the_first_call_stores_the_record_with_its_accounts(self, repo):
        doc = _ui(U, "gmail", accounts=[_acct("ca_1"), _acct("ca_2")], primary_account_id="ca_1")

        created = await repo.create_if_absent(doc)

        assert created is not None
        assert [a.id for a in created.accounts] == ["ca_1", "ca_2"]
        assert created == await repo.get_for_user(U, "gmail")

    async def test_a_record_without_accounts_is_stored_and_cached_fresh(self, repo):
        created = await repo.create_if_absent(_ui(U, "gmail"))

        assert created is not None and created.accounts == []
        assert await repo.get_for_user(U, "gmail") == created

    async def test_a_second_call_returns_none_and_keeps_the_first_record(self, repo):
        await repo.create_if_absent(
            _ui(U, "gmail", accounts=[_acct("ca_1")], primary_account_id="ca_1")
        )

        assert await repo.create_if_absent(_ui(U, "gmail", accounts=[_acct("ca_2")])) is None

        assert [a.id for a in (await repo.get_for_user(U, "gmail")).accounts] == ["ca_1"]


class TestLockRecord:
    async def test_it_takes_the_advisory_lock_of_that_record_and_reads_it_fresh(self, repo):
        await repo.create(_ui(U, "gmail"))

        @unit_of_work
        async def lock_and_look():
            record = await repo.lock_record(U, "gmail")
            [held] = await repo._rows(
                text(
                    "SELECT classid::int AS classid, objid::int AS objid FROM pg_locks"
                    " WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
                )
            )
            [expected] = await repo._rows(
                text("SELECT hashtext(:key) AS objid").bindparams(key=f"{U}:gmail")
            )
            return record, held, expected

        record, held, expected = await lock_and_look()
        assert record is not None and record.integration_id == "gmail"
        assert (held["classid"], held["objid"]) == (
            USER_INTEGRATION_ACCOUNTS_LOCK_CLASS,
            expected["objid"],
        )

    @unit_of_work
    async def test_a_record_that_is_absent_reads_as_none(self, repo):
        assert await repo.lock_record(U, "gmail") is None

    async def test_a_read_after_the_lock_in_the_same_unit_sees_the_units_own_writes(
        self, repo, pg_engine
    ):
        """The cache was warmed before the unit, so only the lock's mark keeps the read off it."""
        await repo.create(_ui(U, "gmail", status="connected"))
        assert (await repo.get_for_user(U, "gmail")).status == "connected"

        @unit_of_work
        async def lock_write_and_read() -> str:
            await repo.lock_record(U, "gmail")
            await repo._rowcount(
                sql_update(UserIntegrationRow)
                .where(UserIntegrationRow.user_id == U)
                .values(status="expired")
            )
            return (await repo.get_for_user(U, "gmail")).status

        assert await lock_write_and_read() == "expired"


class TestWriteFailures:
    async def test_a_record_that_vanishes_mid_write_is_an_error(self, repo):
        with pytest.raises(
            RepositoryError, match="user_integrations record gmail vanished mid-write"
        ):
            await repo._refresh(U, "gmail")

    async def test_an_upsert_that_returns_no_row_is_an_error(self, repo, monkeypatch):
        monkeypatch.setattr(repo, "_one", AsyncMock(return_value=None))

        with pytest.raises(
            RepositoryError, match="user_integrations upsert returned no row for gmail"
        ):
            await repo._upsert(U, "gmail", {"status": "connected"})


class TestAccountRows:
    async def test_a_record_created_with_accounts_reads_them_back(self, repo):
        account = IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")

        created = await repo.create(_ui(U, "gmail", accounts=[account], primary_account_id="ca_1"))

        assert [a.id for a in created.accounts] == ["ca_1"]
        assert created == await repo.get_for_user(U, "gmail")

    async def test_removing_a_record_removes_its_accounts(self, repo, pg_engine: AsyncEngine):
        await repo.save_accounts(
            U,
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        assert await repo.delete_for_user(U, "gmail") is True

        async with pg_engine.connect() as connection:
            left = await connection.execute(text("SELECT count(*) FROM user_integration_accounts"))
            assert left.scalar_one() == 0

    async def test_set_tools_setup_moves_only_out_of_the_named_state(self, repo):
        await repo.create(_ui(U, "notion"))

        assert await repo.set_tools_setup(U, "notion", "running") is True
        assert await repo.set_tools_setup(U, "notion", "ready", only_from="failed") is False
        assert await repo.set_tools_setup(U, "notion", "ready", only_from="running") is True
        assert await repo.set_tools_setup(U, "absent", "ready") is False
        stored = await repo.get_for_user(U, "notion")
        assert stored is not None and stored.tools_setup == "ready"

    async def test_a_read_issue_is_written_only_when_it_changes_and_stamped_while_held(self, repo):
        await repo.create(_ui(U, "notion"))

        assert await repo.set_read_issue(U, "notion", ReadIssue.READ_FAILED) is True
        assert await repo.set_read_issue(U, "notion", ReadIssue.READ_FAILED) is False
        failed = await repo.get_for_user(U, "notion")
        assert failed is not None and failed.read_issue_at is not None
        # A connect clears only its own failure, never a failed read.
        assert (
            await repo.set_read_issue(U, "notion", None, only_from=ReadIssue.CONNECT_FAILED)
            is False
        )
        assert await repo.set_read_issue(U, "notion", None) is True
        assert await repo.set_read_issue(U, "absent", ReadIssue.READ_FAILED) is False
        stored = await repo.get_for_user(U, "notion")
        assert stored is not None and (stored.read_issue, stored.read_issue_at) == (None, None)

    async def test_only_the_first_read_is_stamped(self, repo):
        await repo.create(_ui(U, "notion"))

        assert await repo.mark_first_read(U, "notion") is True
        first = await repo.get_for_user(U, "notion")
        assert await repo.mark_first_read(U, "notion") is False
        again = await repo.get_for_user(U, "notion")
        assert first is not None and again is not None
        assert first.first_read_at is not None and again.first_read_at == first.first_read_at
        assert await repo.mark_first_read(U, "absent") is False

    async def test_user_ids_with_integration_spans_users(self, repo):
        await repo.create(_ui(U, "slack"))
        await repo.create(_ui(V, "slack"))
        await repo.create(_ui(V, "gmail"))

        assert sorted(await repo.user_ids_with_integration("slack")) == sorted([U, V])


class TestRecordVerification:
    """Provider-confirmed writes: the verifier's conditional persistence path."""

    async def test_a_created_row_verifies_to_connected(self, repo):
        await repo.create(_ui(U, "gmail", status="created"))

        assert await repo.record_verification(U, "gmail", status=IntegrationStatus.CONNECTED)

        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == IntegrationStatus.CONNECTED
        assert doc.connected_at is not None
        assert doc.last_verified_at is not None
        assert doc.expired_at is None

    async def test_a_dead_grant_records_its_expiry(self, repo):
        await repo.create(_ui(U, "gmail", status="connected"))

        assert await repo.record_verification(
            U, "gmail", status=IntegrationStatus.EXPIRED, expired_reason="revoked"
        )

        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == IntegrationStatus.EXPIRED
        assert doc.expired_reason == "revoked"
        assert doc.expired_at is not None
        assert doc.last_verified_at is not None

    async def test_a_conditional_write_misses_a_row_stamped_since(self, repo):
        await repo.create(_ui(U, "gmail", status="connected"))

        # A re-auth stamps the verification time; a verifier still holding the
        # pre-callback snapshot (last_verified_at=None) must lose its write.
        assert await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=None,
        )
        assert not await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=None,
        )
        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == IntegrationStatus.CONNECTED

    async def test_a_conditional_verification_never_overwrites_a_moved_row(self, repo):
        await repo.create(_ui(U, "gmail", status="connected"))
        await repo.create(_ui(V, "gmail", status="connected"))

        written = await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.CREATED,
            expected_status=IntegrationStatus.CREATED,
        )

        assert written is False
        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == IntegrationStatus.CONNECTED

        assert await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=doc.last_verified_at,
        )
        doc = await repo.get_for_user(U, "gmail")
        assert doc.status == IntegrationStatus.EXPIRED
        assert doc.expired_reason == "revoked"
        # The write was scoped to this user's record alone.
        other = await repo.get_for_user(V, "gmail")
        assert other is not None and other.status == IntegrationStatus.CONNECTED

    async def test_same_status_reverification_preserves_transition_timestamps(self, repo):
        await repo.create(_ui(U, "gmail", status="connected"))
        first = await repo.get_for_user(U, "gmail")

        assert await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=first.last_verified_at,
        )

        again = await repo.get_for_user(U, "gmail")
        assert again.connected_at == first.connected_at
        assert again.last_verified_at is not None

        assert await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=again.last_verified_at,
        )
        expired = await repo.get_for_user(U, "gmail")
        assert expired.expired_reason == "revoked"
        first_expiry = expired.expired_at

        assert await repo.record_verification(
            U,
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expected_status=IntegrationStatus.EXPIRED,
            expected_last_verified_at=expired.last_verified_at,
        )
        rechecked = await repo.get_for_user(U, "gmail")
        assert rechecked.expired_at == first_expiry
        assert rechecked.expired_reason == "revoked"

    async def test_list_unverified_returns_never_and_stale_oldest_first(self, repo):
        stale_old = datetime.now(UTC) - timedelta(days=2)
        stale_new = datetime.now(UTC) - timedelta(days=1)
        fresh = datetime.now(UTC)
        await repo.create(_ui(U, "notion", last_verified_at=stale_new))
        await repo.create(_ui(U, "github", last_verified_at=fresh))
        await repo.create(_ui(U, "gmail"))
        await repo.create(_ui(U, "slack", last_verified_at=stale_old))

        rows = await repo.list_unverified(before=datetime.now(UTC) - timedelta(hours=12), limit=10)

        assert [d.integration_id for d in rows] == ["gmail", "slack", "notion"]

        bounded = await repo.list_unverified(
            before=datetime.now(UTC) - timedelta(hours=12), limit=1
        )
        assert [d.integration_id for d in bounded] == ["gmail"]

        excluded = await repo.list_unverified(
            before=datetime.now(UTC) - timedelta(hours=12),
            limit=10,
            exclude=[(U, "gmail"), (U, "slack")],
        )
        assert [d.integration_id for d in excluded] == ["notion"]

    async def test_list_unverified_exclude_is_scoped_to_the_pair(self, repo):
        await repo.create(_ui(U, "gmail"))
        await repo.create(_ui(V, "gmail"))

        rows = await repo.list_unverified(
            before=datetime.now(UTC) - timedelta(hours=12),
            limit=10,
            exclude=[(U, "gmail")],
        )

        assert [(d.user_id, d.integration_id) for d in rows] == [(V, "gmail")]

    async def test_list_unverified_excludes_the_exact_horizon(self, repo):
        horizon = datetime.now(UTC) - timedelta(hours=12)
        await repo.create(_ui(U, "slack", last_verified_at=horizon))
        await repo.create(_ui(V, "slack"))

        rows = await repo.list_unverified(before=horizon, limit=10)

        assert [(d.user_id, d.integration_id) for d in rows] == [(V, "slack")]
