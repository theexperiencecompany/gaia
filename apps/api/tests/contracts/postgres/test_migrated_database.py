"""A worker's database is migrated once per schema, not once per process that opens it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest

from tests import helpers


@pytest.fixture
async def database(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """Yield a database this test alone migrates, dropped before and after."""
    url = helpers.worker_database_url("migrated_once")
    await helpers.drop_database(url)
    monkeypatch.setattr(helpers, "_migrated_databases", set())
    await helpers.ensure_migrated_database(url)
    yield url
    await helpers.drop_database(url)


@pytest.fixture
def migrate(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    migrate = AsyncMock()
    monkeypatch.setattr(helpers, "migrate_schema", migrate)
    return migrate


async def _open_in_a_new_process(url: str) -> None:
    helpers._migrated_databases.clear()
    await helpers.ensure_migrated_database(url)


async def test_a_new_process_does_not_migrate_a_database_this_schema_built(
    database: str, migrate: AsyncMock
) -> None:
    await _open_in_a_new_process(database)

    migrate.assert_not_awaited()


async def test_a_changed_schema_migrates_the_database_again_and_once(
    database: str, migrate: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(helpers, "_schema_digest", lambda: "0" * 64)

    await _open_in_a_new_process(database)
    await _open_in_a_new_process(database)

    migrate.assert_awaited_once_with(database)
