"""One SQLite store and one skewed clock for every connected-apps service suite."""

from collections.abc import AsyncIterator, Iterator
import contextlib
from datetime import UTC, datetime
from types import ModuleType
from unittest.mock import patch

from bson import ObjectId
from mcp.shared.auth import OAuthClientMetadata
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db.sql_base import Base
from app.models.connected_app import (
    ConnectedAppClient,
    ConnectedAppCredential,
    ConnectedAppGrant,
)
from app.services import refresh_credential
from app.services.connected_apps import access, clients, consent, grants
from tests.refresh_credential_fakes import ClockAtUtcPlusThree, RotationRetryCache

#: Every module that opens a session or reads the clock; each suite's seams, patched together.
STORE_MODULES: tuple[ModuleType, ...] = (access, clients, consent, grants, refresh_credential)


def client_row(client_id: str, **metadata: object) -> ConnectedAppClient:
    """Build a registered app with a placeholder redirect, as the registry would store it."""
    now = datetime.now(UTC)
    fields: dict[str, object] = {"redirect_uris": ["https://app.example/callback"], **metadata}
    return ConnectedAppClient(
        client_id=client_id,
        client_metadata=OAuthClientMetadata.model_validate(fields),
        client_id_issued_at=now,
        refreshed_at=now,
    )


@pytest.fixture
async def sessions() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c,
                tables=[
                    ConnectedAppGrant.__table__,
                    ConnectedAppCredential.__table__,
                    ConnectedAppClient.__table__,
                ],
            )
        )
    # The default expire_on_commit, as production's AsyncSession(engine): a row read after its
    # commit must be refreshed inside the session or it detaches.
    maker = async_sessionmaker(engine)

    @contextlib.asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with contextlib.ExitStack() as patches:
        for module in STORE_MODULES:
            if hasattr(module, "get_db_session"):
                patches.enter_context(patch.object(module, "get_db_session", _session))
        yield maker
    await engine.dispose()


@pytest.fixture
def cache() -> Iterator[RotationRetryCache]:
    fake = RotationRetryCache()
    with patch.object(refresh_credential, "redis_cache", fake):
        yield fake


@pytest.fixture(autouse=True)
def stores(sessions: async_sessionmaker[AsyncSession], cache: RotationRetryCache) -> Iterator[None]:
    with contextlib.ExitStack() as patches:
        for module in STORE_MODULES:
            patches.enter_context(patch.object(module, "datetime", ClockAtUtcPlusThree))
        yield


@pytest.fixture(autouse=True)
def grant_hooks() -> Iterator[None]:
    """Start every test with no grant hooks: the ledger's, registered on import, needs a real Mongo."""
    with (
        patch.object(grants, "_grant_ended", []),
        patch.object(grants, "_grant_narrowed", []),
    ):
        yield


@pytest.fixture
def user_id() -> str:
    return str(ObjectId())
