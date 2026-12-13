"""Hermetic unit tests for UserIntegrationsRepository: the account-set write and the connected-before read.

The driver is mocked at app.db.repositories.base.get_async_collection (real Mongo
lives in contracts); the reconnect flag on integration:connected rests on
has_connected_before.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError
import pytest

from app.constants.integrations import IntegrationStatus, ToolsSetup
from app.db.repositories.user_integrations import ConnectTransition, UserIntegrationsRepository
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument

# The repository caches reads in Redis; each test gets its own, so none reads another's record.
pytestmark = pytest.mark.usefixtures("fake_redis")

USER_ID = "user_1"
INTEGRATION_ID = "gmail"
CONNECTED_AT = datetime(2026, 9, 1, tzinfo=UTC)


@pytest.fixture
def collection() -> Iterator[MagicMock]:
    driver = MagicMock()
    driver.find_one_and_update = AsyncMock(
        return_value={"user_id": USER_ID, "integration_id": INTEGRATION_ID, "status": "connected"}
    )
    with patch("app.db.repositories.base.get_async_collection", return_value=driver):
        yield driver


def _account() -> IntegrationAccount:
    return IntegrationAccount(
        id="acct_1",
        connected_account_id="ca_1",
        label="ada@acme.com",
        connected_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


class TestSaveAccounts:
    async def test_it_upserts_the_account_set_on_the_users_record(
        self, collection: MagicMock
    ) -> None:
        account = _account()

        doc = await UserIntegrationsRepository().save_accounts(
            USER_ID,
            INTEGRATION_ID,
            accounts=[account],
            primary_account_id="ca_1",
            status=IntegrationStatus.CONNECTED,
        )

        assert doc.integration_id == INTEGRATION_ID
        (filter_, update), kwargs = collection.find_one_and_update.await_args
        assert filter_ == {"user_id": USER_ID, "integration_id": INTEGRATION_ID}
        assert kwargs["upsert"] is True
        now = update["$setOnInsert"]["created_at"]
        assert now.tzinfo is UTC
        assert update == {
            "$set": {
                "user_id": USER_ID,
                "integration_id": INTEGRATION_ID,
                "accounts": [account.model_dump()],
                "primary_account_id": "ca_1",
                "status": "connected",
                "last_verified_at": now,
                "connected_at": now,
                "expired_at": None,
                "expired_reason": None,
            },
            "$setOnInsert": {"created_at": now},
        }

    async def test_a_record_with_no_accounts_left_stamps_no_expiry(
        self, collection: MagicMock
    ) -> None:
        await UserIntegrationsRepository().save_accounts(
            USER_ID,
            INTEGRATION_ID,
            accounts=[],
            primary_account_id=None,
            status=IntegrationStatus.CREATED,
            expired_reason="refresh_token_revoked",
        )

        (_, update), _ = collection.find_one_and_update.await_args
        assert update["$set"] == {
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "accounts": [],
            "primary_account_id": None,
            "status": "created",
        }

    async def test_an_expired_save_stamps_the_expiry_and_the_verification(
        self, collection: MagicMock
    ) -> None:
        account = _account()

        await UserIntegrationsRepository().save_accounts(
            USER_ID,
            INTEGRATION_ID,
            accounts=[account],
            primary_account_id="ca_1",
            status=IntegrationStatus.EXPIRED,
            expired_reason="revoked",
        )

        (_filter, update), _kwargs = collection.find_one_and_update.await_args
        now = update["$setOnInsert"]["created_at"]
        assert update == {
            "$set": {
                "user_id": USER_ID,
                "integration_id": INTEGRATION_ID,
                "accounts": [account.model_dump()],
                "primary_account_id": "ca_1",
                "status": "expired",
                "expired_at": now,
                "last_verified_at": now,
                "expired_reason": "revoked",
            },
            "$setOnInsert": {"created_at": now},
        }

    async def test_a_save_invalidates_only_that_users_cache_scope(
        self, collection: MagicMock
    ) -> None:
        with patch.object(UserIntegrationsRepository, "_invalidate", AsyncMock()) as invalidate:
            await UserIntegrationsRepository().save_accounts(
                USER_ID,
                INTEGRATION_ID,
                accounts=[],
                primary_account_id=None,
                status=IntegrationStatus.CREATED,
            )

        invalidate.assert_awaited_once_with(USER_ID)

    async def test_an_upsert_that_returns_nothing_fails_loud(self, collection: MagicMock) -> None:
        collection.find_one_and_update.return_value = None

        with pytest.raises(
            RuntimeError, match="^user_integrations upsert returned nothing for gmail$"
        ):
            await UserIntegrationsRepository().save_accounts(
                USER_ID,
                INTEGRATION_ID,
                accounts=[],
                primary_account_id=None,
                status=IntegrationStatus.CREATED,
            )


class TestSetAccountNickname:
    async def test_it_names_one_account_in_place_under_that_users_scope(
        self, collection: MagicMock
    ) -> None:
        with patch.object(UserIntegrationsRepository, "_cache_store", AsyncMock()) as store:
            doc = await UserIntegrationsRepository().set_account_nickname(
                USER_ID, INTEGRATION_ID, "acct_1", "Work"
            )

        (filter_, update), kwargs = collection.find_one_and_update.await_args
        assert filter_ == {
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "accounts.id": "acct_1",
        }
        assert update["$set"]["accounts.$[account].nickname"] == "Work"
        # Named by GAIA's own id, so a rename never depends on the provider's.
        assert kwargs["array_filters"] == [{"account.id": "acct_1"}]
        store.assert_awaited_once_with(USER_ID, doc)


class TestSetToolsSetup:
    async def test_a_guarded_write_moves_only_out_of_the_state_it_names(
        self, collection: MagicMock
    ) -> None:
        with patch.object(UserIntegrationsRepository, "_cache_store", AsyncMock()) as store:
            moved = await UserIntegrationsRepository().set_tools_setup(
                USER_ID, INTEGRATION_ID, ToolsSetup.READY, only_from=ToolsSetup.RUNNING
            )

        (filter_, update), _ = collection.find_one_and_update.await_args
        assert moved is True
        assert store.await_args.args[0] == USER_ID
        assert filter_ == {
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "tools_setup": ToolsSetup.RUNNING,
        }
        assert update["$set"] == {"tools_setup": ToolsSetup.READY}

    async def test_an_unguarded_write_sets_the_state_whatever_it_was(
        self, collection: MagicMock
    ) -> None:
        with patch.object(UserIntegrationsRepository, "_cache_store", AsyncMock()):
            await UserIntegrationsRepository().set_tools_setup(
                USER_ID, INTEGRATION_ID, ToolsSetup.RUNNING
            )

        (filter_, _), _ = collection.find_one_and_update.await_args
        assert filter_ == {"user_id": USER_ID, "integration_id": INTEGRATION_ID}

    async def test_a_guard_that_matches_nothing_reports_no_move(
        self, collection: MagicMock
    ) -> None:
        collection.find_one_and_update.return_value = None
        with patch.object(UserIntegrationsRepository, "_cache_store", AsyncMock()):
            moved = await UserIntegrationsRepository().set_tools_setup(
                USER_ID, INTEGRATION_ID, ToolsSetup.READY, only_from=ToolsSetup.RUNNING
            )

        assert moved is False


class TestMarkConnected:
    """The one conditional write that decides whether a CONNECTED status is a new connect."""

    async def test_a_user_without_the_record_gets_one_and_a_first_connect(
        self, collection: MagicMock
    ) -> None:
        collection.find_one_and_update.return_value = None

        transition = await UserIntegrationsRepository().mark_connected(USER_ID, INTEGRATION_ID)

        (filter_, update), kwargs = collection.find_one_and_update.await_args
        assert transition == ConnectTransition(newly_connected=True, reconnected=False)
        assert filter_ == {
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "status": {"$ne": IntegrationStatus.CONNECTED},
        }
        assert kwargs["upsert"] is True
        # The BEFORE image is all this write wants: no read-then-write window to lose.
        assert kwargs["return_document"] is False
        assert update["$set"]["status"] == IntegrationStatus.CONNECTED
        assert update["$set"]["connected_at"].tzinfo is UTC
        assert update["$set"]["last_verified_at"] == update["$set"]["connected_at"]
        assert update["$set"]["expired_at"] is None
        assert update["$set"]["expired_reason"] is None

    @pytest.mark.parametrize(
        ("was_connected", "reconnected"),
        [(False, False), (True, True)],
    )
    async def test_the_record_it_found_says_whether_this_is_a_reconnect(
        self, collection: MagicMock, was_connected: bool, reconnected: bool
    ) -> None:
        collection.find_one_and_update.return_value = {
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "status": "expired",
            "connected_at": CONNECTED_AT if was_connected else None,
        }

        transition = await UserIntegrationsRepository().mark_connected(USER_ID, INTEGRATION_ID)

        assert transition == ConnectTransition(newly_connected=True, reconnected=reconnected)

    async def test_a_write_that_loses_the_race_is_a_reauth_not_a_second_connect(
        self, collection: MagicMock
    ) -> None:
        """Already CONNECTED turns the upsert into a duplicate insert, which must not fire a connect."""
        collection.find_one_and_update.side_effect = [
            DuplicateKeyError("status already connected"),
            {"user_id": USER_ID, "integration_id": INTEGRATION_ID, "status": "connected"},
        ]
        existing = UserIntegrationDocument(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            status=IntegrationStatus.CONNECTED,
            connected_at=CONNECTED_AT,
        )
        with patch.object(
            UserIntegrationsRepository, "get_for_user", AsyncMock(return_value=existing)
        ):
            transition = await UserIntegrationsRepository().mark_connected(USER_ID, INTEGRATION_ID)

        assert transition == ConnectTransition(newly_connected=False, reconnected=True)
        # The re-auth stamps the verification time so a verifier holding the
        # pre-callback snapshot loses its conditional write.
        stamp_filter, stamp_update = collection.find_one_and_update.await_args_list[1].args
        assert stamp_filter == {"user_id": USER_ID, "integration_id": INTEGRATION_ID}
        assert stamp_update["$set"]["last_verified_at"].tzinfo is UTC

    async def test_a_record_connected_before_any_stamp_is_not_a_reconnection(
        self, collection: MagicMock
    ) -> None:
        """A record already CONNECTED without connected_at was never connected by this code."""
        collection.find_one_and_update.side_effect = [
            DuplicateKeyError("status already connected"),
            {"user_id": USER_ID, "integration_id": INTEGRATION_ID, "status": "connected"},
        ]
        legacy = UserIntegrationDocument(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            status=IntegrationStatus.CONNECTED,
            connected_at=None,
        )
        with patch.object(
            UserIntegrationsRepository, "get_for_user", AsyncMock(return_value=legacy)
        ):
            transition = await UserIntegrationsRepository().mark_connected(USER_ID, INTEGRATION_ID)

        assert transition == ConnectTransition(newly_connected=False, reconnected=False)

    async def test_a_duplicate_with_no_record_readable_is_still_not_a_reconnection(
        self, collection: MagicMock
    ) -> None:
        collection.find_one_and_update.side_effect = [
            DuplicateKeyError("status already connected"),
            {"user_id": USER_ID, "integration_id": INTEGRATION_ID, "status": "connected"},
        ]
        with patch.object(UserIntegrationsRepository, "get_for_user", AsyncMock(return_value=None)):
            transition = await UserIntegrationsRepository().mark_connected(USER_ID, INTEGRATION_ID)

        assert transition == ConnectTransition(newly_connected=False, reconnected=False)


async def test_a_transition_stamps_the_record_connected_in_utc(collection: MagicMock) -> None:
    await UserIntegrationsRepository().transition_account(
        USER_ID,
        INTEGRATION_ID,
        "ca_1",
        guard={"status": {"$ne": IntegrationStatus.CONNECTED}},
        updates={
            "status": IntegrationStatus.CONNECTED,
            "expired_at": None,
            "expired_reason": None,
        },
    )

    (filter_, update), kwargs = collection.find_one_and_update.await_args
    assert filter_["accounts"] == {
        "$elemMatch": {"id": "ca_1", "status": {"$ne": IntegrationStatus.CONNECTED}}
    }
    set_fields = update["$set"]
    assert set_fields["status"] == IntegrationStatus.CONNECTED
    assert set_fields["connected_at"].tzinfo is UTC
    assert set_fields["last_verified_at"] == set_fields["connected_at"]
    assert set_fields["expired_at"] is None and set_fields["expired_reason"] is None
    assert set_fields["accounts.$[account].status"] == IntegrationStatus.CONNECTED
    assert set_fields["accounts.$[account].expired_at"] is None
    assert kwargs["array_filters"] == [{"account.id": "ca_1"}]


async def test_an_append_stamps_its_timestamps_in_utc(collection: MagicMock) -> None:
    await UserIntegrationsRepository().append_account_if_absent(
        USER_ID,
        INTEGRATION_ID,
        IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a"),
    )

    _ensure_filter, pipeline = collection.find_one_and_update.await_args_list[-1].args
    stamped = pipeline[0]["$set"]
    assert stamped["connected_at"]["$cond"][2].tzinfo is UTC
    assert stamped["updated_at"]["$cond"][2].tzinfo is UTC
    verified_cond = stamped["last_verified_at"]["$cond"]
    assert verified_cond[0] == stamped["connected_at"]["$cond"][0]
    assert verified_cond[1] == "$last_verified_at"
    assert verified_cond[2].tzinfo is UTC


async def test_a_status_upsert_dates_a_new_record_in_utc(collection: MagicMock) -> None:
    await UserIntegrationsRepository().set_status(
        USER_ID, INTEGRATION_ID, status=IntegrationStatus.EXPIRED, expired_reason="revoked"
    )

    (_filter, update), _kwargs = collection.find_one_and_update.await_args
    created = update["$setOnInsert"]["created_at"]
    assert created.tzinfo is UTC
    set_fields = update["$set"]
    assert set_fields["status"] == IntegrationStatus.EXPIRED
    assert set_fields["user_id"] == USER_ID
    assert set_fields["integration_id"] == INTEGRATION_ID
    assert set_fields["expired_at"].tzinfo is UTC
    assert set_fields["last_verified_at"].tzinfo is UTC
    assert set_fields["expired_reason"] == "revoked"


async def test_a_connected_status_upsert_stamps_verified_in_utc(collection: MagicMock) -> None:
    await UserIntegrationsRepository().set_status(
        USER_ID, INTEGRATION_ID, status=IntegrationStatus.CONNECTED
    )

    (_filter, update), _kwargs = collection.find_one_and_update.await_args
    set_fields = update["$set"]
    assert set_fields["status"] == IntegrationStatus.CONNECTED
    assert set_fields["connected_at"].tzinfo is UTC
    assert set_fields["last_verified_at"].tzinfo is UTC
    assert set_fields["expired_at"] is None
    assert set_fields["expired_reason"] is None


async def test_a_recorded_verification_writes_the_confirmed_fields(collection: MagicMock) -> None:
    await UserIntegrationsRepository().record_verification(
        USER_ID, INTEGRATION_ID, status=IntegrationStatus.CONNECTED
    )

    (filter_, update), kwargs = collection.find_one_and_update.await_args
    assert filter_ == {"user_id": USER_ID, "integration_id": INTEGRATION_ID}
    assert kwargs["upsert"] is True
    now = update["$setOnInsert"]["created_at"]
    assert now.tzinfo is UTC
    assert update == {
        "$set": {
            "status": IntegrationStatus.CONNECTED,
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "last_verified_at": now,
            "connected_at": now,
            "expired_at": None,
            "expired_reason": None,
        },
        "$setOnInsert": {"created_at": now},
    }


async def test_a_recorded_death_writes_the_expiry_fields(collection: MagicMock) -> None:
    await UserIntegrationsRepository().record_verification(
        USER_ID, INTEGRATION_ID, status=IntegrationStatus.EXPIRED, expired_reason="revoked"
    )

    (_filter, update), _kwargs = collection.find_one_and_update.await_args
    now = update["$setOnInsert"]["created_at"]
    assert update == {
        "$set": {
            "status": IntegrationStatus.EXPIRED,
            "user_id": USER_ID,
            "integration_id": INTEGRATION_ID,
            "last_verified_at": now,
            "expired_at": now,
            "expired_reason": "revoked",
        },
        "$setOnInsert": {"created_at": now},
    }


async def test_an_append_that_matches_no_record_fails_naming_the_integration() -> None:
    repo = UserIntegrationsRepository()
    with (
        patch.object(repo, "_apply_raw_update", AsyncMock(return_value=None)),
        patch.object(repo, "_apply_pipeline_update", AsyncMock(return_value=None)),
        pytest.raises(RuntimeError, match=INTEGRATION_ID),
    ):
        await repo.append_account_if_absent(
            USER_ID,
            INTEGRATION_ID,
            IntegrationAccount(id="ca_1", connected_account_id="ca_1", label="a"),
        )


def _row(status: str, connected_at: datetime | None) -> dict[str, Any]:
    return {
        "_id": ObjectId(),
        "user_id": USER_ID,
        "integration_id": "gmail",
        "status": status,
        "connected_at": connected_at,
    }


async def _connected_before(row: dict[str, Any] | None) -> tuple[bool, MagicMock]:
    collection = MagicMock()
    collection.find_one = AsyncMock(return_value=row)
    with patch("app.db.repositories.base.get_async_collection", return_value=collection):
        result = await UserIntegrationsRepository().has_connected_before(USER_ID, "gmail")
    return result, collection


@pytest.mark.parametrize("status", ["connected", "expired", "created"])
async def test_a_record_that_was_ever_connected_counts_whatever_its_status_now(
    status: str,
) -> None:
    connected, _ = await _connected_before(_row(status, CONNECTED_AT))

    assert connected is True


async def test_a_record_never_connected_does_not_count() -> None:
    connected, _ = await _connected_before(_row("created", None))

    assert connected is False


async def test_no_record_does_not_count_and_reads_only_this_users_integration() -> None:
    connected, collection = await _connected_before(None)

    assert connected is False
    (filter_,), _ = collection.find_one.await_args
    assert filter_ == {"user_id": USER_ID, "integration_id": "gmail"}
