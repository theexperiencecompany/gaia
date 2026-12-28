"""Tests for PostgreSQL database layer: engine init, session management, shutdown.

Covers:
- init_postgresql_engine: URL rewriting, engine creation, table creation
- get_postgresql_engine: provider retrieval, RuntimeError on None
- get_db_session: context manager yield, session close
- close_postgresql_db: disposal when initialized, error handling
"""

import asyncio
from collections.abc import Callable, Iterable, Iterator
from contextlib import nullcontext, suppress
import json
from operator import attrgetter
from pathlib import Path
import ssl
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import certifi
from prometheus_client import REGISTRY
import pytest
from sqlalchemy import exc
from sqlalchemy.ext.asyncio import create_async_engine

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.config.settings import Settings, settings
from app.constants.log_tags import LogTag
from app.db import postgresql
from app.db.postgresql import (
    Base,
    TimedQueuePool,
    _adapt_url_for_asyncpg,
    close_postgresql_db,
    create_postgres_engine,
    get_db_session,
    get_postgresql_engine,
    init_postgresql_engine,
    postgres_json,
    run_with_postgres,
    without_nul,
)
from app.db.schema_migrations import upgrade_to_head
from app.utils.background_tasks import IfCut, spawn_background_task
from tests._harness.waits import quiet

#: PlanetScale PgBouncer's server connections per role and database (pscale branch parameters).
PGBOUNCER_DEFAULT_POOL_SIZE = 20
#: uvicorn --workers 1 at replicas 1 in gaia-infra's docker-compose.prod.yml; ARQ runs in-process.
API_PROCESSES = 1
#: Swarm's conntrack forgets an idle TCP flow after about 15 minutes.
SWARM_CONNTRACK_IDLE_SECONDS = 15 * 60


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0.0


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

    async def test_the_engine_pool_is_sized_and_timed_from_settings(self) -> None:
        mock_engine = MagicMock()
        mock_ctx = AsyncMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_ctx.__aexit__ = AsyncMock(return_value=None)
        mock_engine.begin.return_value = mock_ctx

        with (
            patch("app.db.postgresql.settings") as mock_settings,
            patch("app.db.postgresql.create_async_engine", return_value=mock_engine) as mock_create,
            patch("app.db.postgresql.log"),
        ):
            mock_settings.POSTGRES_URL = "postgresql://localhost/test"
            mock_settings.POSTGRES_POOL_SIZE = 7
            mock_settings.POSTGRES_MAX_OVERFLOW = 3
            mock_settings.POSTGRES_POOL_RECYCLE_SECONDS = 111

            await _get_original_init_fn()()

        call_kwargs = mock_create.call_args.kwargs
        assert call_kwargs["json_serializer"] is postgres_json
        assert call_kwargs["poolclass"] is TimedQueuePool
        assert call_kwargs["pool_pre_ping"] is True
        assert call_kwargs["pool_size"] == 7
        assert call_kwargs["max_overflow"] == 3
        assert call_kwargs["pool_recycle"] == 111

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


class TestConnectionBudget:
    """One API process's pools against PlanetScale's PgBouncer (PS-5, probed 2026-12-10)."""

    def test_the_pools_add_up_to_pgbouncers_server_pool(self) -> None:
        fields = Settings.model_fields
        per_process = (
            fields["POSTGRES_POOL_SIZE"].default
            + fields["POSTGRES_MAX_OVERFLOW"].default
            + fields["POSTGRES_CHECKPOINTER_POOL_SIZE"].default
        )
        assert per_process * API_PROCESSES == PGBOUNCER_DEFAULT_POOL_SIZE

    def test_the_pool_settings_are_pinned(self) -> None:
        fields = Settings.model_fields
        assert fields["POSTGRES_POOL_SIZE"].default == 10
        assert fields["POSTGRES_MAX_OVERFLOW"].default == 0
        assert fields["POSTGRES_CHECKPOINTER_POOL_SIZE"].default == 10
        assert fields["POSTGRES_POOL_RECYCLE_SECONDS"].default < SWARM_CONNTRACK_IDLE_SECONDS

    def test_the_checkpointer_pool_defaults_to_its_setting(self) -> None:
        manager = CheckpointerManager(conninfo="postgresql://localhost/test")
        assert manager.max_pool_size == settings.POSTGRES_CHECKPOINTER_POOL_SIZE


class TestTimedQueuePool:
    async def test_a_checkout_that_waits_out_the_pool_timeout_is_observed_as_a_long_wait(
        self,
    ) -> None:
        engine = create_async_engine(
            "sqlite+aiosqlite://",
            poolclass=TimedQueuePool,
            pool_size=1,
            max_overflow=0,
            pool_timeout=0.3,
        )
        waits_before = _sample("gaia_db_pool_wait_seconds_count")
        quick_before = _sample("gaia_db_pool_wait_seconds_bucket", {"le": "0.25"})

        async with engine.connect():
            with pytest.raises(exc.TimeoutError):
                async with engine.connect():
                    pass
        await engine.dispose()

        assert _sample("gaia_db_pool_wait_seconds_count") == waits_before + 2
        # The first checkout got the free connection at once; the second waited 0.3s and gave up.
        assert _sample("gaia_db_pool_wait_seconds_bucket", {"le": "0.25"}) == quick_before + 1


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

        assert create.call_args.kwargs["connect_args"] == {
            "ssl": "require",
            "max_cached_statement_lifetime": 0,
        }

    def test_text_bound_to_a_statement_is_cleaned_of_nul_before_it_runs(self) -> None:
        engine = create_postgres_engine("postgresql://u:p@h/db")

        statement, parameters = "SELECT 1", ("a\x00b", {"k": ["c\x00"]})
        listeners = cast(  # SQLAlchemy builds its dispatch attributes at run time
            "Iterable[Callable[..., tuple[str, object]]]",
            attrgetter("before_cursor_execute")(engine.sync_engine.dispatch),
        )
        for listener in listeners:
            statement, parameters = listener(None, None, statement, parameters, None, False)

        assert (statement, parameters) == ("SELECT 1", ("a\ufffdb", {"k": ["c\ufffd"]}))


class TestRunWithPostgres:
    """What a standalone script runs its work through."""

    @pytest.mark.regression
    @pytest.mark.parametrize("fails", [False, True], ids=["work-done", "work-failed"])
    async def test_what_the_work_detached_is_written_before_the_engine_closes(
        self, monkeypatch: pytest.MonkeyPatch, fails: bool
    ) -> None:
        """A script's model calls spawn their ledger rows, and asyncio.run cancelled every one of them."""
        order: list[str] = []

        async def insert() -> None:
            await quiet()
            order.append("row written")

        async def work() -> str:
            spawn_background_task(insert(), if_cut=IfCut.LOST)
            if fails:
                raise ValueError("the work failed")
            return "result"

        async def close() -> None:
            order.append("engine closed")

        monkeypatch.setattr(postgresql, "init_postgresql_engine", lambda: order.append("engine"))
        monkeypatch.setattr(postgresql, "close_postgresql_db", close)

        with pytest.raises(ValueError, match="the work failed") if fails else nullcontext():
            assert await run_with_postgres(work()) == "result"

        assert order == ["engine", "row written", "engine closed"]

    async def test_work_that_never_ends_does_not_keep_the_script_open(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed = AsyncMock()
        monkeypatch.setattr(postgresql, "init_postgresql_engine", MagicMock())
        monkeypatch.setattr(postgresql, "close_postgresql_db", closed)
        monkeypatch.setattr(postgresql, "_SCRIPT_TAIL_SECONDS", 0.05)

        async def work() -> asyncio.Task[bool]:
            return spawn_background_task(asyncio.Event().wait(), if_cut=IfCut.LOST)

        async with asyncio.timeout(5):
            stuck = await run_with_postgres(work())

        closed.assert_awaited_once()
        stuck.cancel()
