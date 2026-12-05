"""Real-Postgres fixtures for the Postgres repository contracts and the billing pilot.

Each xdist worker of each checkout gets its own database beside DATABASE_URL's
(<db>_pgrepo_<checkout>_<worker>), migrated to head once, and every test starts from empty
tables, so tests may count rows freely. The engine is patched into
app.db.postgresql.get_postgresql_engine, the seam unit_of_work dials through. Redis comes from
the contract conftest's autouse fixture.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
import hashlib
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import uuid

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
from tests.helpers import ensure_postgres_user
from tests.unit.services.conversation.runtime_doubles import FakeClock
from tests.unit.services.conversation.test_conversation_log_contract import UID

import app.db.postgresql as postgresql_module
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import ConversationRepository
from app.db.tables import metadata
from app.models.conversation_models import ConversationDocument
from app.services.conversation.log_store import ConversationLogStore

_migrated: set[str] = set()

#: Inserts the users row a user-owned row's foreign key needs, returning its id.
MakeUser = Callable[[str], Awaitable[str]]


#: Which checkout runs the suite: two worktrees' runs on one lane would truncate each other's rows.
_CHECKOUT = hashlib.sha256(str(Path(__file__).resolve().parents[5]).encode()).hexdigest()[:8]


def _worker_database_url() -> str:
    parts = urlsplit(os.environ["DATABASE_URL"])
    worker = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
    return urlunsplit(parts._replace(path=f"{parts.path}_pgrepo_{_CHECKOUT}_{worker}"))


async def _ensure_migrated(url: str) -> None:
    if url in _migrated:
        return
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    admin = await asyncpg.connect(urlunsplit(parts._replace(path="/postgres", query="")))
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()
    adapted, connect_args = postgresql_module._adapt_url_for_asyncpg(url)
    engine = create_async_engine(adapted, poolclass=NullPool, connect_args=connect_args)
    async with engine.begin() as connection:
        await postgresql_module.bootstrap_schema(connection)
    await engine.dispose()
    _migrated.add(url)


@pytest.fixture
async def pg_engine(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncEngine]:
    """Return this worker's migrated database with every table emptied, wired into the app's engine accessor."""
    url = _worker_database_url()
    await _ensure_migrated(url)
    adapted, connect_args = postgresql_module._adapt_url_for_asyncpg(url)
    engine = create_async_engine(adapted, poolclass=NullPool, connect_args=connect_args)
    tables = ", ".join(f'"{table.name}"' for table in metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {tables} CASCADE"))

    async def engine_accessor() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
    yield engine
    await engine.dispose()


@pytest.fixture
def make_user(pg_engine: AsyncEngine) -> MakeUser:
    """Return an inserter of bare users rows."""

    async def insert(user_id: str) -> str:
        await ensure_postgres_user(pg_engine, user_id)
        return user_id

    return insert


async def create_conversation_head(engine: AsyncEngine, conversation_id: str, user_id: str) -> None:
    """Create the conversations head a log writes to, with its users row, no state and no runner yet."""
    await ensure_postgres_user(engine, user_id)
    await ConversationRepository().create(
        ConversationDocument.model_validate(
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "source": "web",
                "createdAt": datetime.now(UTC).isoformat(),
            }
        )
    )


@pytest.fixture
async def conversation(pg_engine: AsyncEngine) -> str:
    """Return the id of a fresh conversation head owned by UID."""
    conversation_id = f"c-{uuid.uuid4().hex}"
    await create_conversation_head(pg_engine, conversation_id, UID)
    return conversation_id


@pytest.fixture
def log() -> ConversationLogStore:
    """Return the stored conversation log on a fake clock."""
    return ConversationLogStore(ConversationLogRepository(), FakeClock())
