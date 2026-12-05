"""Tests for MongoDB client initialization and collection access.

Covers:
- MongoDB class: init with valid/invalid URI, ping, get_collection
- init_mongodb: caching behavior, connection flow
- Collections module: lazy loading, caching, sync client, __getattr__
"""

from unittest.mock import MagicMock, patch

import pytest

from app.db.mongodb.mongodb import MongoDB, init_mongodb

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
