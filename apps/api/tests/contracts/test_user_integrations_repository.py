"""Contract tests for UserIntegrationsRepository (user-scoped, per-integration)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.agents.tools.integration_account_tools import rename_integration_account
from app.constants.integrations import IntegrationStatus
from app.db.repositories.user_integrations import ConnectTransition, UserIntegrationsRepository
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument


@pytest.fixture
def repo(raw_collection) -> UserIntegrationsRepository:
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
        await repo.create(_ui("u", "slack", status="connected"))
        got = await repo.get_for_user("u", "slack")
        assert got is not None and got.status == "connected"
        assert await repo.exists("u", "slack") is True
        assert await repo.exists("u", "github") is False

    async def test_scoped_to_user(self, repo):
        await repo.create(_ui("owner", "slack"))
        assert await repo.get_for_user("intruder", "slack") is None
        assert await repo.exists("intruder", "slack") is False

    async def test_list_newest_first(self, repo):
        await repo.create(_ui("u", "old", created_at=datetime(2026, 1, 1, tzinfo=UTC)))
        await repo.create(_ui("u", "new", created_at=datetime(2026, 2, 1, tzinfo=UTC)))
        await repo.create(_ui("other", "theirs"))

        listed = await repo.list_for_user_newest_first("u")
        assert [d.integration_id for d in listed] == ["new", "old"]  # created_at desc

    async def test_delete_for_user_is_scoped(self, repo):
        await repo.create(_ui("u", "slack"))
        assert await repo.delete_for_user("other", "slack") is False
        assert await repo.delete_for_user("u", "slack") is True
        assert await repo.exists("u", "slack") is False

    async def test_connected_at_roundtrips(self, repo):
        when = datetime.now(UTC) - timedelta(hours=1)
        await repo.create(_ui("u", "gmail", status="connected", connected_at=when))
        got = await repo.get_for_user("u", "gmail")
        assert got is not None and got.connected_at is not None

    async def test_is_expired_separates_a_dead_connection_from_one_never_made(self, repo):
        # The whole point of the pair: "not connected" is not one state. Only the
        # stored record tells a grant that died from one that was never granted.
        await repo.create(_ui("u", "gmail", status="expired"))
        await repo.create(_ui("u", "slack", status="created"))
        await repo.create(_ui("u", "notion", status="connected"))

        assert await repo.is_expired("u", "gmail") is True
        assert await repo.is_expired("u", "slack") is False
        assert await repo.is_expired("u", "notion") is False
        assert await repo.is_expired("u", "never_added") is False

        assert await repo.is_connected("u", "gmail") is False
        assert await repo.is_connected("u", "notion") is True

    async def test_is_expired_is_scoped_to_the_user(self, repo):
        await repo.create(_ui("owner", "gmail", status="expired"))
        assert await repo.is_expired("intruder", "gmail") is False


class TestSetStatusStamps:
    """The expiry stamps every downstream reader branches on; the service layer's tests use a fake repo, so this is the only proof of the real document shape."""

    async def test_expiring_stamps_when_and_why_the_grant_died(self, repo):
        await repo.create(_ui("u", "gmail", status="connected"))

        assert await repo.set_status(
            "u", "gmail", status="expired", expired_reason="refresh_token_revoked"
        )

        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == "expired"
        assert doc.expired_reason == "refresh_token_revoked"
        assert doc.expired_at is not None

    async def test_reconnecting_clears_the_stamps_so_it_does_not_read_as_broken(self, repo):
        """A live record carrying a stale expired_at looks dead to anything that reads it."""
        await repo.create(_ui("u", "gmail", status="connected"))
        await repo.set_status("u", "gmail", status="expired", expired_reason="revoked")

        assert await repo.set_status("u", "gmail", status="connected")

        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == "connected"
        assert doc.expired_at is None
        assert doc.expired_reason is None
        assert doc.connected_at is not None

    async def test_saving_accounts_round_trips_them_with_their_primary(self, repo):
        await repo.create(_ui("u", "gmail", status="created"))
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
            "u", "gmail", accounts=accounts, primary_account_id="ca_2", status="connected"
        )

        stored = await repo.get_for_user("u", "gmail")
        assert stored == saved
        assert [a.connected_account_id for a in stored.accounts] == ["ca_1", "ca_2"]
        assert stored.accounts[1].identity == {"email": "me@gmail.com"}
        assert stored.primary_account_id == "ca_2"
        assert stored.status == "connected"
        assert stored.connected_at is not None

    async def test_saving_accounts_creates_the_record_when_the_callback_is_first(self, repo):
        saved = await repo.save_accounts(
            "u",
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        assert saved.created_at is not None
        assert (await repo.get_for_user("u", "gmail")) is not None

    async def test_every_account_dead_stamps_the_expiry_and_a_revival_clears_it(self, repo):
        dead = IntegrationAccount(
            id="ca_1", connected_account_id="ca_1", label="a", status="expired"
        )
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[dead],
            primary_account_id="ca_1",
            status="expired",
            expired_reason="revoked",
        )
        expired = await repo.get_for_user("u", "gmail")
        assert expired.expired_at is not None
        assert expired.expired_reason == "revoked"

        live = dead.model_copy(update={"status": "connected"})
        await repo.save_accounts(
            "u", "gmail", accounts=[live], primary_account_id="ca_1", status="connected"
        )

        revived = await repo.get_for_user("u", "gmail")
        assert revived.expired_at is None
        assert revived.expired_reason is None

    async def test_a_status_write_keeps_the_accounts(self, repo):
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        await repo.set_status("u", "gmail", status="created")

        assert [
            a.connected_account_id for a in (await repo.get_for_user("u", "gmail")).accounts
        ] == ["ca_1"]

    async def test_it_is_scoped_to_the_owning_user(self, repo):
        await repo.create(_ui("owner", "gmail", status="connected"))
        await repo.create(_ui("stranger", "gmail", status="connected"))

        await repo.set_status("owner", "gmail", status="expired", expired_reason="revoked")

        assert (await repo.get_for_user("stranger", "gmail")).status == "connected"


# The rename tool reports analytics, whose user id must be a Mongo ObjectId.
OWNER_ID = "6812f0b3c9a14e2b7d5a91cc"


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
        config = {"metadata": {"user_id": OWNER_ID}}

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
                    id="ca_2", connected_account_id="ca_2", label="b", status="expired"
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

    async def test_two_callbacks_restoring_one_expired_account_transition_it_once(
        self, repo, raw_collection
    ):
        """Of two racing restores exactly one wins; the other's guard matches nothing."""
        await repo.save_accounts(
            OWNER_ID,
            "gmail",
            accounts=[
                IntegrationAccount(
                    id="ca_1",
                    connected_account_id="ca_1",
                    label="a",
                    status="expired",
                    expired_at=datetime(2026, 1, 1, tzinfo=UTC),
                    expired_reason="refresh_token_revoked",
                ),
                IntegrationAccount(id="ca_2", connected_account_id="ca_2", label="b"),
            ],
            primary_account_id="ca_1",
            status="expired",
            expired_reason="refresh_token_revoked",
        )

        async def _restore() -> UserIntegrationDocument | None:
            return await repo.transition_account(
                OWNER_ID,
                "gmail",
                "ca_1",
                guard={"status": {"$ne": IntegrationStatus.CONNECTED}},
                updates={
                    "status": IntegrationStatus.CONNECTED,
                    "expired_at": None,
                    "expired_reason": None,
                },
            )

        results = await asyncio.gather(_restore(), _restore())

        assert [r is not None for r in results].count(True) == 1
        stored = await repo.get_for_user(OWNER_ID, "gmail")
        assert stored is not None
        restored = stored.find_account("ca_1")
        assert restored is not None
        assert restored.status == IntegrationStatus.CONNECTED
        assert restored.expired_at is None and restored.expired_reason is None
        # The other account is not rewritten by ca_1's transition.
        assert stored.find_account("ca_2") is not None
        # And the record itself reconnects: the stamps a rename would silently break.
        (raw,) = await raw_collection.find({"user_id": OWNER_ID}).to_list(length=None)
        assert raw["status"] == "connected"
        assert isinstance(raw["connected_at"], datetime)
        assert raw["expired_at"] is None and raw["expired_reason"] is None

    async def test_two_callbacks_for_one_new_account_append_it_once(self, repo, raw_collection):
        """The conditional append stores one account; both callers see the winner's id."""
        first = IntegrationAccount(id="ca_a", connected_account_id="ca_new", label="a")
        second = IntegrationAccount(id="ca_b", connected_account_id="ca_new", label="a")

        results = await asyncio.gather(
            repo.append_account_if_absent(OWNER_ID, "gmail", first),
            repo.append_account_if_absent(OWNER_ID, "gmail", second),
        )

        stored = await repo.get_for_user(OWNER_ID, "gmail")
        assert stored is not None
        (only,) = [a for a in stored.accounts if a.connected_account_id == "ca_new"]
        assert all(r.find_provider_account("ca_new").id == only.id for r in results)
        assert stored.primary_account_id == only.id
        (raw,) = await raw_collection.find({"user_id": OWNER_ID}).to_list(length=None)
        assert raw["status"] == "connected"
        assert raw["primary_account_id"] == only.id
        assert isinstance(raw["created_at"], datetime)
        assert isinstance(raw["connected_at"], datetime)
        assert isinstance(raw["updated_at"], datetime)
        assert raw["expired_at"] is None and raw["expired_reason"] is None

    async def test_concurrent_new_accounts_are_both_appended(self, repo):
        first = IntegrationAccount(id="ca_a", connected_account_id="ca_one", label="a")
        second = IntegrationAccount(id="ca_b", connected_account_id="ca_two", label="b")

        await asyncio.gather(
            repo.append_account_if_absent(OWNER_ID, "gmail", first),
            repo.append_account_if_absent(OWNER_ID, "gmail", second),
        )

        stored = await repo.get_for_user(OWNER_ID, "gmail")
        assert stored is not None
        assert {a.connected_account_id for a in stored.accounts} == {"ca_one", "ca_two"}

    async def test_a_second_new_account_does_not_take_over_the_primary(self, repo):
        first = IntegrationAccount(id="ca_a", connected_account_id="ca_one", label="a")
        second = IntegrationAccount(id="ca_b", connected_account_id="ca_two", label="b")

        await repo.append_account_if_absent(OWNER_ID, "gmail", first)
        await repo.append_account_if_absent(OWNER_ID, "gmail", second)

        stored = await repo.get_for_user(OWNER_ID, "gmail")
        assert stored is not None
        assert stored.primary_account_id == first.id

    async def test_naming_an_account_the_record_lacks_changes_nothing(self, repo):
        await repo.save_accounts(
            OWNER_ID,
            "gmail",
            accounts=[IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a")],
            primary_account_id="ca_1",
            status="connected",
        )

        assert await repo.set_account_nickname(OWNER_ID, "gmail", "ca_gone", "X") is None
        assert await repo.set_account_nickname("stranger", "gmail", "ca_1", "X") is None
        assert (await repo.get_for_user(OWNER_ID, "gmail")).accounts[0].nickname is None


class TestConcurrentConnects:
    """Callbacks landing together connect once, so only one of them queues a learner run.

    The unique index is what decides it: the loser's upsert becomes a duplicate-key
    insert, which the repository reports as a re-auth. Every other test here runs on a
    bare collection, so this class creates the index production has.
    """

    CALLBACKS = 8

    @pytest.fixture
    async def indexed(self, raw_collection):
        await raw_collection.create_index(
            [("user_id", 1), ("integration_id", 1)],
            unique=True,
            name="user_integration_unique",
        )
        return raw_collection

    async def test_callbacks_on_a_created_record_produce_one_connect(self, repo, indexed) -> None:
        await repo.create(_ui(OWNER_ID, "gmail", status="created"))

        transitions = await asyncio.gather(
            *(repo.mark_connected(OWNER_ID, "gmail") for _ in range(self.CALLBACKS))
        )

        assert [t.newly_connected for t in transitions].count(True) == 1
        assert [t.reconnected for t in transitions].count(True) == self.CALLBACKS - 1
        stored = await indexed.find({"user_id": OWNER_ID}).to_list(length=None)
        assert len(stored) == 1
        assert stored[0]["status"] == "connected"

    async def test_callbacks_with_no_record_at_all_produce_one_connect(self, repo, indexed) -> None:
        transitions = await asyncio.gather(
            *(repo.mark_connected(OWNER_ID, "gmail") for _ in range(self.CALLBACKS))
        )

        assert [t.newly_connected for t in transitions].count(True) == 1
        # Whichever callback Mongo ran first inserted the record; gather keeps argument
        # order, so only the counts are deterministic, never which position won.
        assert [t.reconnected for t in transitions].count(False) == 1
        assert [t.reconnected for t in transitions].count(True) == self.CALLBACKS - 1
        stored = await indexed.find({"user_id": OWNER_ID}).to_list(length=None)
        assert len(stored) == 1

    async def test_a_later_connect_reports_a_reconnection_not_a_new_one(
        self, repo, indexed
    ) -> None:
        await repo.mark_connected(OWNER_ID, "gmail")

        assert await repo.mark_connected(OWNER_ID, "gmail") == ConnectTransition(
            newly_connected=False, reconnected=True
        )

    async def test_the_connect_clears_the_expiry_and_stamps_the_record(self, repo, indexed) -> None:
        """A revival must not read as still broken, and a record this write creates is dated."""
        await repo.create(
            _ui(
                OWNER_ID,
                "gmail",
                status="expired",
                expired_at=datetime(2026, 1, 1, tzinfo=UTC),
                expired_reason="refresh_token_revoked",
            )
        )

        await repo.mark_connected(OWNER_ID, "gmail")

        (stored,) = await indexed.find({"user_id": OWNER_ID}).to_list(length=None)
        assert stored["status"] == "connected"
        assert stored["expired_at"] is None
        assert stored["expired_reason"] is None
        assert isinstance(stored["created_at"], datetime)

    async def test_a_record_the_write_creates_is_dated(self, repo, indexed) -> None:
        await repo.mark_connected(OWNER_ID, "gmail")

        (stored,) = await indexed.find({"user_id": OWNER_ID}).to_list(length=None)
        # The key itself, not a model default: a renamed field would leave the record undated.
        assert isinstance(stored["created_at"], datetime)
        assert stored["status"] == "connected"


class TestTheReadCache:
    """A read after any write sees the write, never the record cached before it.

    Account records are read on every tool call and trigger event, so they live in Redis.
    """

    @pytest.fixture
    def repo(self, raw_collection, redis) -> UserIntegrationsRepository:
        return UserIntegrationsRepository()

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

    async def test_a_read_is_served_from_redis_once_cached(self, repo, raw_collection):
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        first = await repo.get_for_user("u", "gmail")
        # Written behind the repository's back: only a cached read still sees the old record.
        await raw_collection.update_one({"user_id": "u"}, {"$set": {"status": "expired"}})

        assert (await repo.get_for_user("u", "gmail")) == first

    async def test_saving_accounts_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user("u", "gmail")
        await repo.list_for_user("u")

        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[self._account("acct_1"), self._account("acct_2")],
            primary_account_id="acct_2",
            status="connected",
        )

        stored = await repo.get_for_user("u", "gmail")
        assert [a.id for a in stored.accounts] == ["acct_1", "acct_2"]
        assert stored.primary_account_id == "acct_2"
        [listed] = await repo.list_for_user("u")
        assert listed.primary_account_id == "acct_2"

    async def test_a_first_connect_insert_is_seen_by_the_next_list(self, repo):
        """The BEFORE image of an insert is None, which must still drop cached lists."""
        assert await repo.list_for_user("u") == []

        await repo.mark_connected("u", "gmail")

        [listed] = await repo.list_for_user("u")
        assert listed.integration_id == "gmail"
        assert listed.connected_at is not None

    async def test_a_page_of_the_list_is_cached_apart_from_the_whole_list(self, repo):
        for integration_id in ("github", "gmail", "notion"):
            await repo.save_accounts(
                "u",
                integration_id,
                accounts=[self._account(f"acct_{integration_id}")],
                primary_account_id=f"acct_{integration_id}",
                status="connected",
            )
        by_name = [("integration_id", 1)]

        first_two = await repo.list_for_user("u", sort=by_name, limit=2)
        after_first = await repo.list_for_user("u", sort=by_name, skip=1)
        everything = await repo.list_for_user("u", sort=by_name)

        assert [d.integration_id for d in first_two] == ["github", "gmail"]
        assert [d.integration_id for d in after_first] == ["gmail", "notion"]
        assert [d.integration_id for d in everything] == ["github", "gmail", "notion"]

    async def test_naming_an_account_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user("u", "gmail")

        await repo.set_account_nickname("u", "gmail", "acct_1", "Work")

        assert (await repo.get_for_user("u", "gmail")).accounts[0].nickname == "Work"

    async def test_removing_the_record_is_seen_by_the_next_read(self, repo):
        await repo.save_accounts(
            "u",
            "gmail",
            accounts=[self._account("acct_1")],
            primary_account_id="acct_1",
            status="connected",
        )
        await repo.get_for_user("u", "gmail")

        await repo.delete_for_user("u", "gmail")

        assert await repo.get_for_user("u", "gmail") is None

    async def test_one_users_write_leaves_anothers_cached_record_alone(self, repo):
        for user in ("u", "v"):
            await repo.save_accounts(
                user,
                "gmail",
                accounts=[self._account("acct_1")],
                primary_account_id="acct_1",
                status="connected",
            )
            await repo.get_for_user(user, "gmail")

        await repo.set_account_nickname("u", "gmail", "acct_1", "Work")

        assert (await repo.get_for_user("v", "gmail")).accounts[0].nickname is None

    async def test_one_users_write_bumps_only_that_users_generation(self, repo, redis):
        for user in ("u", "v"):
            await repo.save_accounts(
                user,
                "gmail",
                accounts=[self._account("acct_1")],
                primary_account_id="acct_1",
                status="connected",
            )
        before = {u: await redis.get(repo.cache_policy.generation_key(u)) for u in ("u", "v")}

        await repo.set_account_nickname("u", "gmail", "acct_1", "Work")

        assert int(await redis.get(repo.cache_policy.generation_key("u"))) == int(before["u"]) + 1
        assert await redis.get(repo.cache_policy.generation_key("v")) == before["v"]


class TestRecordVerification:
    """Provider-confirmed writes: the verifier's only persistence path."""

    async def test_a_created_row_verifies_to_connected(self, repo):
        await repo.create(_ui("u", "gmail", status="created"))

        assert await repo.record_verification("u", "gmail", status=IntegrationStatus.CONNECTED)

        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == IntegrationStatus.CONNECTED
        assert doc.connected_at is not None
        assert doc.last_verified_at is not None
        assert doc.expired_at is None

    async def test_a_dead_grant_records_its_expiry(self, repo):
        await repo.create(_ui("u", "gmail", status="connected"))

        assert await repo.record_verification(
            "u", "gmail", status=IntegrationStatus.EXPIRED, expired_reason="revoked"
        )

        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == IntegrationStatus.EXPIRED
        assert doc.expired_reason == "revoked"
        assert doc.expired_at is not None
        assert doc.last_verified_at is not None

    async def test_verification_upserts_a_row_the_callback_never_created(self, repo):
        assert await repo.record_verification("u", "gmail", status=IntegrationStatus.CONNECTED)

        doc = await repo.get_for_user("u", "gmail")
        assert doc is not None and doc.status == IntegrationStatus.CONNECTED

    async def test_a_conditional_verification_never_overwrites_a_moved_row(self, repo):
        await repo.create(_ui("u", "gmail", status="connected"))

        written = await repo.record_verification(
            "u",
            "gmail",
            status=IntegrationStatus.CREATED,
            expected_status=IntegrationStatus.CREATED,
        )

        assert written is False
        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == IntegrationStatus.CONNECTED

        assert await repo.record_verification(
            "u",
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
            expected_status=IntegrationStatus.CONNECTED,
        )
        doc = await repo.get_for_user("u", "gmail")
        assert doc.status == IntegrationStatus.EXPIRED
        assert doc.expired_reason == "revoked"

    async def test_same_status_reverification_preserves_transition_timestamps(self, repo):
        await repo.create(_ui("u", "gmail", status="connected"))
        first = await repo.get_for_user("u", "gmail")

        assert await repo.record_verification(
            "u",
            "gmail",
            status=IntegrationStatus.CONNECTED,
            expected_status=IntegrationStatus.CONNECTED,
        )

        again = await repo.get_for_user("u", "gmail")
        assert again.connected_at == first.connected_at
        assert again.last_verified_at is not None

        assert await repo.record_verification(
            "u",
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
            expected_status=IntegrationStatus.CONNECTED,
            expected_last_verified_at=again.last_verified_at,
        )
        expired = await repo.get_for_user("u", "gmail")
        assert expired.expired_reason == "revoked"
        first_expiry = expired.expired_at

        assert await repo.record_verification(
            "u",
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expected_status=IntegrationStatus.EXPIRED,
            expected_last_verified_at=expired.last_verified_at,
        )
        rechecked = await repo.get_for_user("u", "gmail")
        assert rechecked.expired_at == first_expiry
        assert rechecked.expired_reason == "revoked"

    async def test_list_unverified_returns_never_and_stale_oldest_first(self, repo):
        stale_old = datetime.now(UTC) - timedelta(days=2)
        stale_new = datetime.now(UTC) - timedelta(days=1)
        fresh = datetime.now(UTC)
        # Scrambled insertion order: only the last_verified_at sort (nulls
        # first, then oldest) produces the expected sequence.
        await repo.create(_ui("u", "stale_new", last_verified_at=stale_new))
        await repo.create(_ui("u", "fresh", last_verified_at=fresh))
        await repo.create(_ui("u", "never"))
        await repo.create(_ui("u", "stale_old", last_verified_at=stale_old))

        rows = await repo.list_unverified(before=datetime.now(UTC) - timedelta(hours=12), limit=10)

        assert [d.integration_id for d in rows] == ["never", "stale_old", "stale_new"]

        bounded = await repo.list_unverified(
            before=datetime.now(UTC) - timedelta(hours=12), limit=1
        )
        assert [d.integration_id for d in bounded] == ["never"]

        excluded = await repo.list_unverified(
            before=datetime.now(UTC) - timedelta(hours=12),
            limit=10,
            exclude=[("u", "never"), ("u", "stale_old")],
        )
        assert [d.integration_id for d in excluded] == ["stale_new"]
