"""Tests for MongoDB client initialization, collection access, and index creation.

Covers:
- MongoDB class: init with valid/invalid URI, ping, get_collection, _initialize_indexes
- init_mongodb: caching behavior, connection flow
- Collections module: lazy loading, caching, sync client, __getattr__
- Indexes module: create_all_indexes, individual index creators, error handling
"""

from unittest.mock import AsyncMock, MagicMock, call, patch

from pymongo.errors import DuplicateKeyError
import pytest

from app.db.mongodb import indexes as indexes_module
from app.db.mongodb.indexes import (
    create_conversation_indexes,
    create_payment_indexes,
    create_playbook_indexes,
    create_short_link_indexes,
)
from app.db.mongodb.mongodb import MongoDB, init_mongodb
from app.db.repositories.short_links import LIVE_TARGET_UNIQUE_INDEX

# ---------------------------------------------------------------------------
# MongoDB class — __init__
# ---------------------------------------------------------------------------


class TestMongoDBInit:
    """Tests for MongoDB.__init__ constructor."""

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch("app.db.mongodb.mongodb.log")
    def test_successful_init(self, mock_log: MagicMock, mock_motor: MagicMock) -> None:
        """Valid URI and db_name should create client and database."""
        mock_client = MagicMock()
        mock_db = MagicMock()
        mock_client.get_database.return_value = mock_db
        mock_motor.return_value = mock_client

        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")

        mock_motor.assert_called_once()
        mock_client.get_database.assert_called_once_with("test_db")
        assert mongo.client is mock_client
        assert mongo.database is mock_db
        mock_log.set.assert_called_once()

    @patch("app.db.mongodb.mongodb.log")
    def test_none_uri_exits(self, mock_log: MagicMock) -> None:
        """None URI should log an error and call sys.exit(1)."""
        with pytest.raises(SystemExit) as exc_info:
            MongoDB(uri=None, db_name="test_db")

        assert exc_info.value.code == 1
        mock_log.error.assert_called_once()
        assert "URI" in mock_log.error.call_args[0][0]

    @patch("app.db.mongodb.mongodb.log")
    def test_empty_string_uri_exits(self, mock_log: MagicMock) -> None:
        """Empty string URI should also exit since it is falsy."""
        with pytest.raises(SystemExit) as exc_info:
            MongoDB(uri="", db_name="test_db")

        assert exc_info.value.code == 1

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient", side_effect=Exception("conn error"))
    @patch("app.db.mongodb.mongodb.log")
    def test_motor_exception_exits(self, mock_log: MagicMock, mock_motor: MagicMock) -> None:
        """Exception during Motor client creation should log error and exit."""
        with pytest.raises(SystemExit) as exc_info:
            MongoDB(uri="mongodb://bad-host:27017", db_name="test_db")

        assert exc_info.value.code == 1
        # Should log connection error status
        error_calls = [c for c in mock_log.set.call_args_list if "error" in str(c)]
        assert len(error_calls) >= 1
        mock_log.error.assert_called_once()
        # The message is a constant identifier; the exception rides in kwargs,
        # so one event name stays queryable instead of sharding into thousands.
        message, kwargs = mock_log.error.call_args[0][0], mock_log.error.call_args[1]
        assert "conn error" not in message
        assert kwargs["error"] == "conn error"
        assert kwargs["error_type"] == "Exception"


# ---------------------------------------------------------------------------
# MongoDB class — ping
# ---------------------------------------------------------------------------


class TestMongoDBPing:
    """Tests for MongoDB.ping()."""

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch("app.db.mongodb.mongodb.pymongo.MongoClient")
    @patch("app.db.mongodb.mongodb.log")
    def test_ping_success(
        self,
        mock_log: MagicMock,
        mock_sync_client_cls: MagicMock,
        mock_motor: MagicMock,
    ) -> None:
        """Successful ping should not log errors."""
        mock_motor.return_value = MagicMock()
        mock_sync = MagicMock()
        mock_sync_client_cls.return_value = mock_sync

        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")
        mongo.ping()

        mock_sync.admin.command.assert_called_once_with("ping")
        mock_sync.close.assert_called_once()

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch(
        "app.db.mongodb.mongodb.pymongo.MongoClient",
        side_effect=Exception("ping failed"),
    )
    @patch("app.db.mongodb.mongodb.log")
    def test_ping_failure_logs_error(
        self,
        mock_log: MagicMock,
        mock_sync_client_cls: MagicMock,
        mock_motor: MagicMock,
    ) -> None:
        """Failed ping should log error but not raise."""
        mock_motor.return_value = MagicMock()

        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")
        # Reset log mock to clear init calls
        mock_log.reset_mock()

        mongo.ping()

        mock_log.error.assert_called_once()
        assert "Ping failed" in mock_log.error.call_args[0][0]


# ---------------------------------------------------------------------------
# MongoDB class — _initialize_indexes
# ---------------------------------------------------------------------------


class TestMongoDBInitializeIndexes:
    """Tests for MongoDB._initialize_indexes()."""

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch("app.db.mongodb.mongodb.log")
    async def test_initialize_indexes_calls_create_all(
        self, mock_log: MagicMock, mock_motor: MagicMock
    ) -> None:
        """Should import and call create_all_indexes."""
        mock_motor.return_value = MagicMock()
        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")

        with patch(
            "app.db.mongodb.indexes.create_all_indexes", new_callable=AsyncMock
        ) as mock_create:
            await mongo._initialize_indexes()
            mock_create.assert_awaited_once()

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch("app.db.mongodb.mongodb.log")
    async def test_initialize_indexes_propagates_exception(
        self, mock_log: MagicMock, mock_motor: MagicMock
    ) -> None:
        """Propagate exceptions so boot aborts instead of coming up healthy."""
        mock_motor.return_value = MagicMock()
        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")
        mock_log.reset_mock()

        with patch(
            "app.db.mongodb.indexes.create_all_indexes",
            new_callable=AsyncMock,
            side_effect=RuntimeError("index boom"),
        ):
            with pytest.raises(RuntimeError, match="index boom"):
                await mongo._initialize_indexes()


# ---------------------------------------------------------------------------
# MongoDB class — get_collection
# ---------------------------------------------------------------------------


class TestMongoDBGetCollection:
    """Tests for MongoDB.get_collection()."""

    @patch("app.db.mongodb.mongodb.AsyncIOMotorClient")
    @patch("app.db.mongodb.mongodb.log")
    def test_get_collection_delegates_to_database(
        self, mock_log: MagicMock, mock_motor: MagicMock
    ) -> None:
        """get_collection should delegate to the database object."""
        mock_db = MagicMock()
        mock_db.get_collection.return_value = "fake_collection"
        mock_motor.return_value = MagicMock()
        mock_motor.return_value.get_database.return_value = mock_db

        mongo = MongoDB(uri="mongodb://localhost:27017", db_name="test_db")
        result = mongo.get_collection("users")

        mock_db.get_collection.assert_called_once_with("users")
        assert result == "fake_collection"


# ---------------------------------------------------------------------------
# init_mongodb (module-level factory)
# ---------------------------------------------------------------------------


class TestInitMongodb:
    """Tests for the init_mongodb() factory function."""

    @patch("app.db.mongodb.mongodb.MongoDB")
    @patch("app.db.mongodb.mongodb.log")
    def test_creates_instance_and_pings(self, mock_log: MagicMock, mock_class: MagicMock) -> None:
        """init_mongodb should create a MongoDB instance, call ping, and return it."""
        # Clear LRU cache from previous runs
        init_mongodb.cache_clear()

        mock_instance = MagicMock()
        mock_class.return_value = mock_instance

        result = init_mongodb()

        mock_class.assert_called_once()
        mock_instance.ping.assert_called_once()
        assert result is mock_instance

        # Clean up for other tests
        init_mongodb.cache_clear()

    @patch("app.db.mongodb.mongodb.MongoDB")
    @patch("app.db.mongodb.mongodb.log")
    def test_lru_cache_returns_same_instance(
        self, mock_log: MagicMock, mock_class: MagicMock
    ) -> None:
        """Repeated calls should return the same cached instance."""
        init_mongodb.cache_clear()

        mock_instance = MagicMock()
        mock_class.return_value = mock_instance

        first = init_mongodb()
        second = init_mongodb()

        # Only one MongoDB instance should be created
        assert mock_class.call_count == 1
        assert first is second

        init_mongodb.cache_clear()


# ---------------------------------------------------------------------------
# Collections module — lazy loading
# ---------------------------------------------------------------------------


class TestCollectionsLazyLoading:
    """Tests for the collections lazy loading module."""

    @patch("app.db.mongodb.collections._collections_cache", {})
    @patch("app.db.mongodb.collections.log")
    def test_get_mongodb_instance_initializes_once(self, mock_log: MagicMock) -> None:
        """_get_mongodb_instance should call init_mongodb and cache the result."""
        import app.db.mongodb.collections as collections_mod
        import app.db.mongodb.mongodb as mongodb_mod

        mock_instance = MagicMock()

        # The real _get_mongodb_instance function — conftest replaces it globally,
        # so we must restore the real implementation for this test.
        def _real_get_mongodb_instance():
            if collections_mod._mongodb_instance is None:
                collections_mod._mongodb_instance = mongodb_mod.init_mongodb()
            return collections_mod._mongodb_instance

        old_fn = collections_mod._get_mongodb_instance
        old_instance = collections_mod._mongodb_instance
        old_init = mongodb_mod.init_mongodb
        collections_mod._get_mongodb_instance = _real_get_mongodb_instance
        collections_mod._mongodb_instance = None
        try:
            mock_init = MagicMock(return_value=mock_instance)
            mongodb_mod.init_mongodb = mock_init

            result = collections_mod._get_mongodb_instance()
            assert result is mock_instance
            mock_init.assert_called_once()
        finally:
            mongodb_mod.init_mongodb = old_init
            collections_mod._mongodb_instance = old_instance
            collections_mod._get_mongodb_instance = old_fn

    @patch("app.db.mongodb.collections._collections_cache", {})
    @patch("app.db.mongodb.collections.log")
    def test_get_collection_creates_and_caches(self, mock_log: MagicMock) -> None:
        """_get_collection should create the collection on first call, cache on second."""
        mock_instance = MagicMock()
        mock_collection = MagicMock()
        mock_instance.get_collection.return_value = mock_collection

        with patch(
            "app.db.mongodb.collections._get_mongodb_instance",
            return_value=mock_instance,
        ):
            from app.db.mongodb.collections import _get_collection

            first = _get_collection("users")
            second = _get_collection("users")

            assert first is mock_collection
            assert second is mock_collection
            # Should only be created once
            mock_instance.get_collection.assert_called_once_with("users")

    @patch("app.db.mongodb.collections._collections_cache", {})
    @patch("app.db.mongodb.collections.log")
    def test_get_collection_different_names(self, mock_log: MagicMock) -> None:
        """Different collection names should create separate collections."""
        mock_instance = MagicMock()
        col_a = MagicMock(name="col_a")
        col_b = MagicMock(name="col_b")
        mock_instance.get_collection.side_effect = lambda n: col_a if n == "a" else col_b

        with patch(
            "app.db.mongodb.collections._get_mongodb_instance",
            return_value=mock_instance,
        ):
            from app.db.mongodb.collections import _get_collection

            result_a = _get_collection("a")
            result_b = _get_collection("b")

            assert result_a is col_a
            assert result_b is col_b


# ---------------------------------------------------------------------------
# Collections module — get_async_collection
# ---------------------------------------------------------------------------


class TestGetAsyncCollection:
    """The single supported accessor; named per-collection module attributes were removed once every domain moved behind a repository."""

    def test_resolves_by_mongo_name(self) -> None:
        with patch("app.db.mongodb.collections._get_collection") as mock_get:
            mock_get.return_value = MagicMock()

            from app.db.mongodb.collections import get_async_collection

            get_async_collection("users")
            mock_get.assert_called_once_with("users")

    def test_named_collection_attributes_are_gone(self) -> None:
        from app.db.mongodb import collections as collections_mod

        for attr in ("users_collection", "todos_collection", "workflows_collection"):
            with pytest.raises(AttributeError):
                getattr(collections_mod, attr)


# ---------------------------------------------------------------------------
# Indexes — create_all_indexes
# ---------------------------------------------------------------------------

# Every creator create_all_indexes() gathers, read off the module so a new creator
# can never be left unpatched here and run against the real MongoDB.
_INDEX_CREATORS = [
    name
    for name in dir(indexes_module)
    if name.startswith("create_") and name.endswith("_indexes") and name != "create_all_indexes"
]


class TestCreateWaitIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_one_wait_per_waiter_and_an_unanswered_ask_expires(
        self, mock_get_collection: MagicMock
    ) -> None:
        collection = MagicMock()
        collection.create_index = AsyncMock()
        mock_get_collection.return_value = collection

        await indexes_module.create_wait_indexes()

        mock_get_collection.assert_called_once_with("waits")
        collection.create_index.assert_any_await(
            [("user_id", 1), ("condition", 1), ("subject_id", 1), ("waiter", 1), ("waiter_id", 1)],
            unique=True,
        )
        collection.create_index.assert_any_await("created_at", expireAfterSeconds=7 * 24 * 3600)
        collection.create_index.assert_any_await(
            [
                ("user_id", 1),
                ("condition", 1),
                ("waiter", 1),
                ("waiter_id", 1),
                ("created_at", -1),
            ]
        )


class TestCreateUserIntegrationIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_the_verification_sweep_index_is_created(
        self, mock_get_collection: MagicMock
    ) -> None:
        """The daily reconciler sorts by last_verified_at across users."""
        collection = MagicMock()
        collection.create_index = AsyncMock()
        mock_get_collection.return_value = collection

        await indexes_module.create_user_integration_indexes()

        mock_get_collection.assert_called_once_with("user_integrations")
        collection.create_index.assert_any_await(
            [("last_verified_at", 1)], name="user_integration_last_verified"
        )


class TestCreateBrowserTasksIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_history_and_a_domains_newest_handoff_each_have_an_index(
        self, mock_get_collection: MagicMock
    ) -> None:
        """An unattended browser run reads the user's newest handoff on a domain before it opens."""
        collection = MagicMock()
        collection.create_index = AsyncMock()
        mock_get_collection.return_value = collection

        await indexes_module.create_browser_tasks_indexes()

        mock_get_collection.assert_called_once_with("browser_tasks")
        assert collection.create_index.await_args_list == [
            call([("user_id", 1), ("created_at", -1)]),
            call([("user_id", 1), ("handoff_domain", 1), ("created_at", -1)]),
        ]


class TestCreatePlaybookIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_one_playbook_per_workflow_is_a_unique_index(
        self, mock_get_collection: MagicMock
    ) -> None:
        """The repository's atomic upsert relies on the (workflow_id, user_id) unique index to reject the loser of a concurrent race."""
        collection = MagicMock()
        collection.create_index = AsyncMock()
        mock_get_collection.return_value = collection

        await create_playbook_indexes()

        mock_get_collection.assert_called_once_with("playbooks")
        collection.create_index.assert_awaited_once_with(
            [("workflow_id", 1), ("user_id", 1)], unique=True
        )


class TestCreateShortLinkIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_one_live_link_per_target_is_a_unique_index(
        self, mock_get_collection: MagicMock
    ) -> None:
        """Two overlapping mints for one owner's target must collide on the index."""
        collection = MagicMock()
        collection.create_index = AsyncMock()
        mock_get_collection.return_value = collection

        await create_short_link_indexes()

        collection.create_index.assert_any_await(
            [
                ("user_id", 1),
                ("target.type", 1),
                ("target.id", 1),
                ("target.conversation_id", 1),
                ("target.path", 1),
            ],
            unique=True,
            partialFilterExpression={"revoked": False},
            name=LIVE_TARGET_UNIQUE_INDEX,
        )


def _collections_by_name(mock_get_collection: MagicMock) -> dict[str, MagicMock]:
    """Give each collection name its own mock, recording every create_index await."""
    collections: dict[str, MagicMock] = {}

    def collection_for(name: str) -> MagicMock:
        if name not in collections:
            collection = MagicMock()
            collection.create_index = AsyncMock()
            collection.drop_index = AsyncMock()
            collections[name] = collection
        return collections[name]

    mock_get_collection.side_effect = collection_for
    return collections


class TestCreateConversationIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_a_tracked_todo_has_at_most_one_chat(
        self, mock_get_collection: MagicMock
    ) -> None:
        """A run and an "Open chat" tap at once both create; the unique binding makes one of them lose."""
        collections = _collections_by_name(mock_get_collection)

        await create_conversation_indexes()

        collections["conversations"].create_index.assert_any_await(
            [("user_id", 1), ("todo_id", 1)],
            unique=True,
            name="user_todo_conversation_unique",
            partialFilterExpression={"todo_id": {"$type": "string"}},
        )

    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_entries_take_one_seq_and_one_id_each_per_conversation(
        self, mock_get_collection: MagicMock
    ) -> None:
        """The append protocol's duplicate-key handling relies on exactly these two unique indexes."""
        collections = _collections_by_name(mock_get_collection)

        await create_conversation_indexes()

        assert sorted(collections) == ["conversation_entries", "conversations"]
        calls = collections["conversation_entries"].create_index.await_args_list
        assert [(call.args, call.kwargs) for call in calls] == [
            (
                ([("user_id", 1), ("conversation_id", 1), ("seq", 1)],),
                {"unique": True, "name": "user_conversation_seq_unique"},
            ),
            (
                ([("user_id", 1), ("conversation_id", 1), ("id", 1)],),
                {"unique": True, "name": "user_conversation_id_unique"},
            ),
            (([("user_id", 1), ("id", 1)],), {"name": "user_entry_id"}),
            (
                ([("user_id", 1), ("reply_id", 1)],),
                {
                    "name": "user_entry_reply_id",
                    "partialFilterExpression": {"reply_id": {"$type": "string"}},
                },
            ),
            (([("user_id", 1), ("kind", 1), ("at", 1)],), {"name": "user_entry_kind_at"}),
            (
                ([("user_id", 1), ("at", 1)],),
                {"name": "user_pinned_at", "partialFilterExpression": {"pinned": True}},
            ),
            (
                ([("outputs_dropped", 1), ("at", 1)],),
                {
                    "name": "entry_outputs_to_drop",
                    "partialFilterExpression": {"tool_data.0": {"$exists": True}},
                },
            ),
            (
                ([("type", 1)],),
                {"name": "message_shaped", "partialFilterExpression": {"type": {"$exists": True}}},
            ),
            *[
                (
                    ([(field, 1)],),
                    {
                        "name": f"renamed_{field}",
                        "partialFilterExpression": {field: {"$exists": True}},
                    },
                )
                for field in ("summary", "decision", "heard_text", "run.reservation")
            ],
        ]
        heads = [call.args[0] for call in collections["conversations"].create_index.await_args_list]
        assert [("user_id", 1), ("messages.message_id", 1)] not in heads


class TestCreatePaymentIndexes:
    @patch("app.db.mongodb.indexes.get_async_collection")
    async def test_checkout_sessions_indexes_back_the_webhook_race_lookups(
        self, mock_get_collection: MagicMock
    ) -> None:
        """A checkout session is looked up by its unique provider session_id and listed per user newest-first."""
        collections: dict[str, MagicMock] = {}

        def collection_for(name: str) -> MagicMock:
            if name not in collections:
                collection = MagicMock()
                collection.create_index = AsyncMock()
                collections[name] = collection
            return collections[name]

        mock_get_collection.side_effect = collection_for

        await create_payment_indexes()

        assert "checkout_sessions" in collections
        checkout_calls = collections["checkout_sessions"].create_index.await_args_list
        assert [call.args for call in checkout_calls] == [
            ("session_id",),
            ([("user_id", 1), ("created_at", -1)],),
        ]
        assert [call.kwargs for call in checkout_calls] == [{"unique": True}, {}]


class TestCreateAllIndexes:
    """Tests for create_all_indexes() and its error handling."""

    @patch("app.db.mongodb.indexes.log")
    async def test_a_failed_short_links_index_build_is_not_swallowed(
        self, mock_log: MagicMock
    ) -> None:
        """A failed short_links index build must stop index creation, not become a log line."""
        patches = {
            name: patch(f"app.db.mongodb.indexes.{name}", new_callable=AsyncMock)
            for name in _INDEX_CREATORS
        }
        mocks = {name: p.start() for name, p in patches.items()}
        mocks["create_short_link_indexes"].side_effect = DuplicateKeyError("E11000 duplicate key")

        try:
            from app.db.mongodb.indexes import create_all_indexes

            with pytest.raises(DuplicateKeyError):
                await create_all_indexes()
        finally:
            for p in patches.values():
                p.stop()

    @pytest.mark.parametrize(
        "creator",
        ["create_briefing_indexes", "create_scout_indexes", "create_signal_memory_indexes"],
    )
    @patch("app.db.mongodb.indexes.log")
    async def test_a_failed_brief_store_index_build_stops_startup(
        self, mock_log: MagicMock, creator: str
    ) -> None:
        """Their unique keys are what make a rerun replace a brief, scout or memory, not add one."""
        patches = {
            name: patch(f"app.db.mongodb.indexes.{name}", new_callable=AsyncMock)
            for name in _INDEX_CREATORS
        }
        mocks = {name: p.start() for name, p in patches.items()}
        mocks[creator].side_effect = DuplicateKeyError("E11000 duplicate key")

        try:
            from app.db.mongodb.indexes import create_all_indexes

            with pytest.raises(DuplicateKeyError):
                await create_all_indexes()
        finally:
            for p in patches.values():
                p.stop()

    @patch("app.db.mongodb.indexes.log")
    async def test_create_all_indexes_success(self, mock_log: MagicMock) -> None:
        """All index creators succeeding should report full success."""
        # Patch all individual creators to be no-op coroutines
        patches = {}
        for name in _INDEX_CREATORS:
            patches[name] = patch(
                f"app.db.mongodb.indexes.{name}",
                new_callable=AsyncMock,
            )

        # Enter all patches
        mocks = {}
        for name, p in patches.items():
            mocks[name] = p.start()

        try:
            from app.db.mongodb.indexes import create_all_indexes

            await create_all_indexes()

            # All creators should be awaited
            for name, mock_fn in mocks.items():
                mock_fn.assert_awaited_once()

            # Check success log
            info_messages = [c[0][0] for c in mock_log.info.call_args_list]
            success_msgs = [m for m in info_messages if "completed" in m.lower()]
            assert len(success_msgs) >= 1
        finally:
            for p in patches.values():
                p.stop()

    @patch("app.db.mongodb.indexes.log")
    async def test_create_all_indexes_partial_failure(self, mock_log: MagicMock) -> None:
        """Some index creators failing should be reported as exceptions, not crash."""
        patches_dict = {}
        for name in _INDEX_CREATORS:
            patches_dict[name] = patch(
                f"app.db.mongodb.indexes.{name}",
                new_callable=AsyncMock,
            )

        mocks = {}
        for name, p in patches_dict.items():
            mocks[name] = p.start()

        # Make the first creator raise
        mocks["create_user_indexes"].side_effect = RuntimeError("user index fail")

        try:
            from app.db.mongodb.indexes import create_all_indexes

            await create_all_indexes()

            # Should log the failure for users
            failed_collections = [
                c.kwargs["collection_name"] for c in mock_log.error.call_args_list
            ]
            assert failed_collections == ["users"]

            # Should also log a warning summarising every failed collection
            mock_log.warning.assert_called_once()
            assert mock_log.warning.call_args.kwargs["failed_collections"] == ["users"]
        finally:
            for p in patches_dict.values():
                p.stop()

    @patch("app.db.mongodb.indexes.log")
    @pytest.mark.parametrize(
        ("creator", "collection"),
        [
            ("create_local_credential_indexes", "auth_credentials"),
            ("create_local_invite_indexes", "auth_invites"),
            ("create_instance_settings_indexes", "instance_settings"),
            ("create_provider_credential_indexes", "provider_credentials"),
            ("create_conversation_indexes", "conversations"),
        ],
    )
    async def test_create_all_indexes_security_critical_failure_raises(
        self,
        mock_log: MagicMock,
        creator: str,
        collection: str,
    ) -> None:
        """Abort startup when a security-critical index build fails; the indexes are the enforcement."""
        patches_dict = {
            name: patch(f"app.db.mongodb.indexes.{name}", new_callable=AsyncMock)
            for name in _INDEX_CREATORS
        }
        mocks = {name: p.start() for name, p in patches_dict.items()}

        # Make only the security-critical creator raise
        mocks[creator].side_effect = RuntimeError("duplicate key E11000")

        try:
            from app.db.mongodb.indexes import create_all_indexes

            with pytest.raises(RuntimeError) as exc_info:
                await create_all_indexes()
        finally:
            for p in patches_dict.values():
                p.stop()

        # The error names the collection and the underlying cause
        message = str(exc_info.value)
        assert "Security-critical" in message
        assert collection in message
        assert "duplicate key E11000" in message

        # The existing per-collection error logging still ran first
        logged_collections = [
            c.kwargs["collection_name"]
            for c in mock_log.error.call_args_list
            if "collection_name" in c.kwargs
        ]
        assert collection in logged_collections

    @patch("app.db.mongodb.indexes.log")
    async def test_create_all_indexes_mixed_failures_still_raise(self, mock_log: MagicMock) -> None:
        """A simultaneous non-critical failure doesn't soften the critical abort."""
        patches_dict = {}
        for name in _INDEX_CREATORS:
            patches_dict[name] = patch(
                f"app.db.mongodb.indexes.{name}",
                new_callable=AsyncMock,
            )

        mocks = {}
        for name, p in patches_dict.items():
            mocks[name] = p.start()

        mocks["create_user_indexes"].side_effect = RuntimeError("user index fail")
        mocks["create_local_credential_indexes"].side_effect = RuntimeError("slot duplicate")

        try:
            from app.db.mongodb.indexes import create_all_indexes

            with pytest.raises(RuntimeError) as exc_info:
                await create_all_indexes()
        finally:
            for p in patches_dict.values():
                p.stop()

        # Both failures got their per-collection error log before the abort
        logged_collections = [
            c.kwargs["collection_name"]
            for c in mock_log.error.call_args_list
            if "collection_name" in c.kwargs
        ]
        assert set(logged_collections) == {"users", "auth_credentials"}
        assert "auth_credentials" in str(exc_info.value)

    @patch("app.db.mongodb.indexes.log")
    async def test_create_all_indexes_critical_error_propagates(self, mock_log: MagicMock) -> None:
        """A critical error in the orchestration itself should propagate."""

        async def _gather_explodes(*coros, **_kwargs):
            for c in coros:
                c.close()
            raise RuntimeError("gather exploded")

        with patch(
            "app.db.mongodb.indexes.asyncio.gather",
            side_effect=_gather_explodes,
        ):
            from app.db.mongodb.indexes import create_all_indexes

            with pytest.raises(RuntimeError, match="gather exploded"):
                await create_all_indexes()


# ---------------------------------------------------------------------------
# Indexes — _create_index_safe
# ---------------------------------------------------------------------------


class TestCreateIndexSafe:
    """Tests for _create_index_safe helper."""

    async def test_creates_index_normally(self) -> None:
        """Should delegate to collection.create_index on success."""
        from app.db.mongodb.indexes import _create_index_safe

        mock_collection = AsyncMock()
        await _create_index_safe(mock_collection, "field_name", unique=True)

        mock_collection.create_index.assert_awaited_once_with("field_name", unique=True)

    async def test_silently_skips_index_options_conflict(self) -> None:
        """IndexOptionsConflict errors should be silently swallowed."""
        from app.db.mongodb.indexes import _create_index_safe

        mock_collection = AsyncMock()
        mock_collection.create_index.side_effect = Exception(
            "IndexOptionsConflict: index already exists with different name"
        )

        # Should not raise
        await _create_index_safe(mock_collection, "field_name")

    async def test_silently_skips_code_85(self) -> None:
        """Errors containing code 85 should be silently swallowed."""
        from app.db.mongodb.indexes import _create_index_safe

        mock_collection = AsyncMock()
        mock_collection.create_index.side_effect = Exception(
            "{'code': 85, 'errmsg': 'index options conflict'}"
        )

        # Should not raise
        await _create_index_safe(mock_collection, [("a", 1)])

    async def test_reraises_other_exceptions(self) -> None:
        """Non-conflict exceptions should be re-raised."""
        from app.db.mongodb.indexes import _create_index_safe

        mock_collection = AsyncMock()
        mock_collection.create_index.side_effect = RuntimeError("network error")

        with pytest.raises(RuntimeError, match="network error"):
            await _create_index_safe(mock_collection, "field_name")


# ---------------------------------------------------------------------------
# Indexes — individual index creator functions
# ---------------------------------------------------------------------------


class TestIndividualIndexCreators:
    """Spot-check a few representative index creator functions."""

    async def test_create_user_indexes_calls_gather(self) -> None:
        """create_user_indexes should call create_index multiple times via gather."""
        mock_collection = AsyncMock()

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log"),
        ):
            from app.db.mongodb.indexes import create_user_indexes

            await create_user_indexes()

            # Should have called create_index for email (unique) plus several compound indexes
            assert mock_collection.create_index.await_count >= 5

    async def test_create_user_indexes_error_propagates(self) -> None:
        """Exception in create_user_indexes should be re-raised."""
        mock_collection = AsyncMock()
        mock_collection.create_index.side_effect = RuntimeError("timeout")

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log"),
        ):
            from app.db.mongodb.indexes import create_user_indexes

            with pytest.raises(RuntimeError, match="timeout"):
                await create_user_indexes()

    async def test_create_todo_indexes_includes_text_index(self) -> None:
        """create_todo_indexes should include a text search index."""
        mock_collection = AsyncMock()

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log"),
        ):
            from app.db.mongodb.indexes import create_todo_indexes

            await create_todo_indexes()

            # Check that at least one call includes "text" index type
            text_calls = [
                c
                for c in mock_collection.create_index.call_args_list
                if any(isinstance(arg, list) and any(t == "text" for _, t in arg) for arg in c.args)
            ]
            assert len(text_calls) >= 1

    async def test_create_processed_webhook_indexes_has_ttl(self) -> None:
        """create_processed_webhook_indexes should include a TTL index."""
        mock_collection = AsyncMock()

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log"),
        ):
            from app.db.mongodb.indexes import create_processed_webhook_indexes

            await create_processed_webhook_indexes()

            # Check that expireAfterSeconds appears in kwargs
            ttl_calls = [
                c
                for c in mock_collection.create_index.call_args_list
                if c.kwargs.get("expireAfterSeconds") is not None
            ]
            assert len(ttl_calls) >= 1
            assert ttl_calls[0].kwargs["expireAfterSeconds"] == 2592000  # 30 days


# ---------------------------------------------------------------------------


class TestBackfillIntegrationSlugs:
    """Tests for the slug backfill helper."""

    async def test_backfill_no_documents(self) -> None:
        """When no docs need backfill, should do nothing."""
        mock_collection = MagicMock()
        mock_collection.update_one = AsyncMock()
        mock_cursor = MagicMock()
        mock_cursor.to_list = AsyncMock(return_value=[])
        mock_collection.find.return_value = mock_cursor

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log"),
        ):
            from app.db.mongodb.indexes import _backfill_integration_slugs

            await _backfill_integration_slugs()

        mock_collection.update_one.assert_not_awaited()

    async def test_backfill_updates_documents(self) -> None:
        """When docs exist, should generate slugs and update them."""
        doc = {"integration_id": "int_1", "name": "My Tool", "category": "productivity"}

        mock_collection = MagicMock()
        mock_collection.update_one = AsyncMock()
        # First call returns docs, second returns empty (loop exit)
        mock_cursor_with_docs = MagicMock()
        mock_cursor_with_docs.to_list = AsyncMock(return_value=[doc])
        mock_cursor_empty = MagicMock()
        mock_cursor_empty.to_list = AsyncMock(return_value=[])
        mock_collection.find.side_effect = [mock_cursor_with_docs, mock_cursor_empty]

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.integration_repository") as mock_repo,
            patch("app.db.mongodb.indexes.log"),
        ):
            mock_repo.ensure_unique_slug = AsyncMock(return_value="my-tool-productivity")
            from app.db.mongodb.indexes import _backfill_integration_slugs

            await _backfill_integration_slugs()

        mock_collection.update_one.assert_awaited_once()

    async def test_backfill_handles_exception(self) -> None:
        """Exception during backfill should be caught (non-fatal)."""
        mock_collection = MagicMock()
        mock_collection.find.side_effect = RuntimeError("query failed")

        with (
            patch("app.db.mongodb.indexes.get_async_collection", return_value=mock_collection),
            patch("app.db.mongodb.indexes.log") as mock_log,
        ):
            from app.db.mongodb.indexes import _backfill_integration_slugs

            # Should not raise
            await _backfill_integration_slugs()

        mock_log.warning.assert_called_once()
