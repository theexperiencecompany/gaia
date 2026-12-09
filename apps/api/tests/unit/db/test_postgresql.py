"""Tests for PostgreSQL database layer: engine init, session management, shutdown.

Covers:
- init_postgresql_engine: URL rewriting, engine creation, table creation
- get_postgresql_engine: provider retrieval, RuntimeError on None
- get_db_session: context manager yield, session close
- close_postgresql_db: disposal when initialized, error handling
"""

from collections.abc import Iterator
from contextlib import suppress
import json
from pathlib import Path
import ssl
from unittest.mock import AsyncMock, MagicMock, patch

import certifi
import pytest

from app.constants.log_tags import LogTag
from app.db.postgresql import (
    Base,
    _adapt_url_for_asyncpg,
    close_postgresql_db,
    create_postgres_engine,
    get_db_session,
    get_postgresql_engine,
    init_postgresql_engine,
    postgres_json,
    without_nul,
)
from app.db.schema_migrations import upgrade_to_head


def _get_original_init_fn():
    """Extract the original async function wrapped by @lazy_provider.

    The decorator replaces the function with register_provider — a closure
    whose __wrapped__ attribute is not set.  The original coroutine function
    is captured in the closure and can be retrieved from the providers registry
    after calling the registration helper once.
    """
    from app.core.lazy_loader import providers

    # Calling the decorated name triggers registration and returns a LazyLoader
    if not providers.is_available("postgresql_engine"):
        # Called for the registration side effect only — whether connecting to a
        # real Postgres succeeds is irrelevant here, and there is none under unit
        # tests. suppress() says that; a bare except/pass just looks like a bug.
        with suppress(Exception):
            init_postgresql_engine()
    try:
        loader = providers._providers["postgresql_engine"]
        return loader.loader_func
    except KeyError:
        # Force registration
        init_postgresql_engine()
        loader = providers._providers["postgresql_engine"]
        return loader.loader_func


# ---------------------------------------------------------------------------
# get_postgresql_engine
# ---------------------------------------------------------------------------


class TestGetPostgresqlEngine:
    """Tests for get_postgresql_engine()."""

    async def test_returns_engine_from_provider(self) -> None:
        """Should return the engine when the provider resolves successfully."""
        mock_engine = MagicMock()

        with patch(
            "app.db.postgresql.providers.aget",
            new_callable=AsyncMock,
            return_value=mock_engine,
        ):
            result = await get_postgresql_engine()

        assert result is mock_engine

    async def test_raises_runtime_error_when_none(self) -> None:
        """Should raise RuntimeError when provider returns None."""
        with patch(
            "app.db.postgresql.providers.aget",
            new_callable=AsyncMock,
            return_value=None,
        ):
            with pytest.raises(RuntimeError, match=r"^PostgreSQL engine not available$"):
                await get_postgresql_engine()

    async def test_passes_correct_provider_name(self) -> None:
        """Should request the 'postgresql_engine' provider by name."""
        mock_engine = MagicMock()

        with patch(
            "app.db.postgresql.providers.aget",
            new_callable=AsyncMock,
            return_value=mock_engine,
        ) as mock_aget:
            await get_postgresql_engine()

        mock_aget.assert_awaited_once_with("postgresql_engine")


# ---------------------------------------------------------------------------
# get_db_session
# ---------------------------------------------------------------------------


class TestGetDbSession:
    """Tests for the get_db_session() async context manager."""

    async def test_yields_session_and_closes(self) -> None:
        """Should yield an AsyncSession and close it after the block."""
        mock_engine = MagicMock()
        mock_session = AsyncMock()

        with (
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
                return_value=mock_engine,
            ),
            patch("app.db.postgresql.AsyncSession") as mock_session_cls,
        ):
            # AsyncSession as context manager
            mock_session_cls.return_value.__aenter__ = AsyncMock(return_value=mock_session)
            mock_session_cls.return_value.__aexit__ = AsyncMock(return_value=None)

            async with get_db_session() as session:
                assert session is mock_session

            mock_session.close.assert_awaited_once()

    async def test_closes_session_on_exception(self) -> None:
        """Session should be closed even if an exception occurs in the block."""
        mock_engine = MagicMock()
        mock_session = AsyncMock()

        with (
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
                return_value=mock_engine,
            ),
            patch("app.db.postgresql.AsyncSession") as mock_session_cls,
        ):
            mock_session_cls.return_value.__aenter__ = AsyncMock(return_value=mock_session)
            mock_session_cls.return_value.__aexit__ = AsyncMock(return_value=None)

            with pytest.raises(ValueError, match="test error"):
                async with get_db_session():
                    raise ValueError("test error")

            mock_session.close.assert_awaited_once()

    async def test_propagates_engine_error(self) -> None:
        """If get_postgresql_engine raises, it should propagate."""
        with patch(
            "app.db.postgresql.get_postgresql_engine",
            new_callable=AsyncMock,
            side_effect=RuntimeError("engine unavailable"),
        ):
            with pytest.raises(RuntimeError, match="engine unavailable"):
                async with get_db_session():
                    pass  # pragma: no cover


# ---------------------------------------------------------------------------
# close_postgresql_db
# ---------------------------------------------------------------------------


class TestClosePostgresqlDb:
    """Tests for close_postgresql_db() shutdown function."""

    async def test_disposes_engine_when_initialized(self) -> None:
        """When PostgreSQL is initialized, should dispose the engine."""
        mock_engine = AsyncMock()
        keys: list[str] = []

        def initialized(key: str) -> bool:
            keys.append(key)
            return True

        with (
            patch("app.db.postgresql.providers.is_initialized", side_effect=initialized),
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
                return_value=mock_engine,
            ),
            patch("app.db.postgresql.log") as mock_log,
        ):
            await close_postgresql_db()

        assert keys == ["postgresql_engine"]
        mock_engine.dispose.assert_awaited_once()
        mock_log.info.assert_called_once_with(f"{LogTag.STARTUP} PostgreSQL connections closed")

    async def test_skips_disposal_when_not_initialized(self) -> None:
        """When PostgreSQL was never initialized, should do nothing."""
        with (
            patch("app.db.postgresql.providers.is_initialized", return_value=False),
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
            ) as mock_get,
            patch("app.db.postgresql.log"),
        ):
            await close_postgresql_db()

        mock_get.assert_not_awaited()

    async def test_disposal_failure_is_logged_not_raised(self) -> None:
        """A dispose failure must be logged with the error details, not raised."""
        mock_engine = AsyncMock()
        mock_engine.dispose.side_effect = RuntimeError("pool closed")
        error = RuntimeError("pool closed")

        with (
            patch("app.db.postgresql.providers.is_initialized", return_value=True),
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
                return_value=mock_engine,
            ),
            patch("app.db.postgresql.log") as mock_log,
        ):
            # Dispose raises inside close; the except path must swallow it.
            mock_engine.dispose.side_effect = error
            await close_postgresql_db()

        mock_log.error.assert_called_once_with(
            f"{LogTag.STARTUP} Error closing PostgreSQL connections",
            error=str(error),
            error_type=type(error).__name__,
        )

    async def test_logs_error_on_disposal_exception(self) -> None:
        """If engine.dispose() raises, should log the error."""
        mock_engine = AsyncMock()
        mock_engine.dispose.side_effect = RuntimeError("dispose failed")

        with (
            patch("app.db.postgresql.providers.is_initialized", return_value=True),
            patch(
                "app.db.postgresql.get_postgresql_engine",
                new_callable=AsyncMock,
                return_value=mock_engine,
            ),
            patch("app.db.postgresql.log") as mock_log,
        ):
            # Should not raise
            await close_postgresql_db()

        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error"] == "dispose failed"


# ---------------------------------------------------------------------------
# init_postgresql_engine (decorated function)
# ---------------------------------------------------------------------------


class TestInitPostgresqlEngine:
    """Tests for the init_postgresql_engine() lazy provider function."""

    @pytest.fixture(autouse=True)
    def instrument(self) -> Iterator[MagicMock]:
        """Stub the event hooks: these engines are mocks SQLAlchemy cannot attach events to."""
        with (
            patch("app.db.postgresql.instrument_postgres") as instrument,
            patch("app.db.postgresql.event.listen"),
        ):
            yield instrument

    async def test_the_engine_it_builds_is_instrumented_for_turn_timings(
        self, instrument: MagicMock
    ) -> None:
        mock_engine = MagicMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine),
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://user:pass@host:5432/db"
            await _get_original_init_fn()()

        instrument.assert_called_once_with(mock_engine)

    async def test_url_rewriting_postgresql_to_asyncpg(self) -> None:
        """Should rewrite 'postgresql://' to 'postgresql+asyncpg://' in the URL."""
        mock_engine = MagicMock()
        mock_conn = AsyncMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine) as mock_create,
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://user:pass@host:5432/db"

            result = await _get_original_init_fn()()

            # Verify the URL was rewritten
            call_kwargs = mock_create.call_args
            assert "postgresql+asyncpg://" in call_kwargs.kwargs.get(
                "url", call_kwargs.args[0] if call_kwargs.args else ""
            )
            assert result is mock_engine

    async def test_the_engine_keeps_bound_values_out_of_its_errors(self) -> None:
        """A DBAPIError's text otherwise carries its parameters: a user's search query, verbatim."""
        mock_engine = MagicMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine) as create,
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://localhost/test"

            await _get_original_init_fn()()

        assert create.call_args.kwargs["hide_parameters"] is True

    async def test_migrates_the_schema_to_head_on_init(self) -> None:
        """Startup applies the pending Alembic revisions before the engine serves anything."""
        mock_engine = MagicMock()
        mock_conn = AsyncMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine),
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://localhost/test"

            await _get_original_init_fn()()

            assert [call.args[0] for call in mock_conn.run_sync.await_args_list] == [
                upgrade_to_head
            ]

    async def test_engine_pool_configuration(self) -> None:
        """Engine should be created with expected pool settings."""
        mock_engine = MagicMock()
        mock_conn = AsyncMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine) as mock_create,
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://localhost/test"

            await _get_original_init_fn()()

            call_kwargs = mock_create.call_args.kwargs
            assert call_kwargs["json_serializer"] is postgres_json
            assert call_kwargs["pool_pre_ping"] is True
            assert call_kwargs["pool_size"] == 5
            assert call_kwargs["max_overflow"] == 10

    async def test_url_already_asyncpg_not_double_rewritten(self) -> None:
        """If URL already uses asyncpg, the replace should still work correctly."""
        mock_engine = MagicMock()
        mock_conn = AsyncMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_conn)
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine) as mock_create,
            patch("app.db.postgresql.log"),
        ):
            # URL that doesn't have plain "postgresql://" won't be rewritten
            mock_settings.POSTGRES_URL = "postgresql+asyncpg://host/db"

            await _get_original_init_fn()()

            call_kwargs = mock_create.call_args
            url = call_kwargs.kwargs.get("url", "")
            # Should not have double +asyncpg
            assert "asyncpg+asyncpg" not in url


# ---------------------------------------------------------------------------
# Base declarative model
# ---------------------------------------------------------------------------


class TestBaseDeclarativeModel:
    """Tests for the SQLAlchemy Base."""

    def test_base_exists(self) -> None:
        """Base should be a declarative base for defining ORM models."""
        assert Base is not None
        assert hasattr(Base, "metadata")


def _first_pem(bundle: str) -> str:
    """Return the first certificate of a PEM bundle."""
    text = Path(bundle).read_text()
    end = "-----END CERTIFICATE-----"
    return text[text.index("-----BEGIN CERTIFICATE-----") : text.index(end) + len(end)]


class TestAdaptUrlForAsyncpg:
    """Direct tests for the sslmode -> ssl connect_arg translation.

    init_postgresql_engine tests exercise the URL rewrite, but none carried
    an sslmode query param — the ssl branches were unobserved (the mutation
    lane flagged a surviving mutant there).
    """

    def test_sslmode_require_passes_through_and_is_stripped(self) -> None:
        url, args = _adapt_url_for_asyncpg("postgresql://u:p@h:5432/db?sslmode=require")

        assert url == "postgresql+asyncpg://u:p@h:5432/db"
        assert args == {"ssl": "require"}

    def test_sslmode_disable_sets_ssl_false(self) -> None:
        url, args = _adapt_url_for_asyncpg("postgresql://u:p@h:5432/db?sslmode=disable")

        assert url == "postgresql+asyncpg://u:p@h:5432/db"
        assert args == {"ssl": False}

    def test_sslmode_prefer_still_falls_back_to_plain(self) -> None:
        url, args = _adapt_url_for_asyncpg("postgresql://u:p@h:5432/db?sslmode=prefer")

        assert args["ssl"] == "prefer"

    def test_verify_full_with_the_system_store_verifies_the_server_and_its_name(self) -> None:
        """Regression: PlanetScale's URL (sslrootcert=system) failed to connect, and verify-full never verified."""
        url, args = _adapt_url_for_asyncpg(
            "postgresql://u:p@h:5432/db?sslmode=verify-full&sslrootcert=system"
        )

        context = args["ssl"]
        assert url == "postgresql+asyncpg://u:p@h:5432/db"
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode is ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_a_ca_file_is_the_only_trust_the_context_loads(self, tmp_path: Path) -> None:
        ca = tmp_path / "ca.pem"
        ca.write_text(_first_pem(certifi.where()))

        _, args = _adapt_url_for_asyncpg(
            f"postgresql://u:p@h/db?sslmode=verify-ca&sslrootcert={ca}"
        )

        context = args["ssl"]
        assert isinstance(context, ssl.SSLContext)
        assert len(context.get_ca_certs()) == 1

    def test_verify_ca_checks_the_chain_but_not_the_name(self, tmp_path: Path) -> None:
        ca = tmp_path / "ca.pem"
        ca.write_text(Path(certifi.where()).read_text())

        _, args = _adapt_url_for_asyncpg(
            f"postgresql://u:p@h/db?sslmode=verify-ca&sslrootcert={ca}"
        )

        context = args["ssl"]
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode is ssl.CERT_REQUIRED
        assert context.check_hostname is False

    @pytest.mark.parametrize(
        ("query", "message"),
        [("sslmode=verify-full", "needs sslrootcert"), ("sslmode=bogus", "not a libpq sslmode")],
    )
    def test_a_verifying_mode_without_a_root_or_an_unknown_mode_is_refused(
        self, query: str, message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            _adapt_url_for_asyncpg(f"postgresql://u:p@h/db?{query}")

    def test_no_sslmode_leaves_ssl_unset(self) -> None:
        url, args = _adapt_url_for_asyncpg("postgresql://u:p@h:5432/db")

        assert url == "postgresql+asyncpg://u:p@h:5432/db"
        assert args == {}

    def test_other_query_params_survive(self) -> None:
        url, args = _adapt_url_for_asyncpg(
            "postgresql://u:p@h:5432/db?application_name=x&sslmode=require"
        )

        assert url == "postgresql+asyncpg://u:p@h:5432/db?application_name=x"
        assert args == {"ssl": "require"}

    def test_blank_query_values_survive(self) -> None:
        url, _ = _adapt_url_for_asyncpg("postgresql://u:p@h:5432/db?flag=&sslmode=disable")

        assert "flag=" in url
        assert url.startswith("postgresql+asyncpg://")


class TestPostgresJson:
    """Postgres refuses a NUL in JSONB; tool output read off binary files carries them."""

    def test_a_nul_anywhere_becomes_the_replacement_character(self) -> None:
        value = {"out\x00put": ["a\x00b", {"deep": "\x00"}]}

        assert json.loads(postgres_json(value)) == {
            "out\ufffdput": ["a\ufffdb", {"deep": "\ufffd"}]
        }

    def test_text_that_spells_the_escape_survives(self) -> None:
        value = {"code": "\\u0000 and \\\x00"}

        assert json.loads(postgres_json(value)) == {"code": "\\u0000 and \\\ufffd"}

    def test_json_without_a_nul_is_what_json_dumps_writes(self) -> None:
        value = {"a": [1, "é", None]}

        assert postgres_json(value) == json.dumps(value)


class TestWithoutNul:
    """A text column refuses U+0000 as JSONB does, so bound text carries the stand-in instead."""

    def test_every_text_a_statement_binds_is_cleaned_wherever_it_nests(self) -> None:
        bound = ("a\x00b", 7, ["x\x00", ("y\x00",)], {"k": "v\x00"}, None)

        assert without_nul(bound) == (
            "a\ufffdb",
            7,
            ["x\ufffd", ("y\ufffd",)],
            {"k": "v\ufffd"},
            None,
        )


class TestCreatePostgresEngine:
    """The engine every writer shares: the URL's SSL mapping reaches the driver and NULs never reach the server."""

    def test_the_ssl_a_url_asks_for_reaches_the_driver(self) -> None:
        with (
            patch("app.db.postgresql.create_async_engine") as create,
            patch("app.db.postgresql.event.listen"),
        ):
            create_postgres_engine("postgresql://u:p@h/db?sslmode=require")

        assert create.call_args.kwargs["connect_args"] == {"ssl": "require"}

    def test_text_bound_to_a_statement_is_cleaned_of_nul_before_it_runs(self) -> None:
        engine = create_postgres_engine("postgresql://u:p@h/db")

        statement, parameters = "SELECT 1", ("a\x00b", {"k": ["c\x00"]})
        for listener in engine.sync_engine.dispatch.before_cursor_execute:
            statement, parameters = listener(None, None, statement, parameters, None, False)

        assert (statement, parameters) == ("SELECT 1", ("a\ufffdb", {"k": ["c\ufffd"]}))
