"""The checkpointer's tables on real Postgres: concurrent starters each bring an empty database up."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from tests.helpers import worker_database_url

from app.agents.core.graph_builder.checkpointer_manager import migrate_langgraph_tables

LANGGRAPH_TABLES = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}


async def _admin(url: str) -> asyncpg.Connection:
    return await asyncpg.connect(urlunsplit(urlsplit(url)._replace(path="/postgres", query="")))


@pytest.fixture
async def empty_database() -> AsyncIterator[str]:
    """Return the URL of a database with no tables in it."""
    url = worker_database_url("langgraph")
    name = urlsplit(url).path.lstrip("/")
    admin = await _admin(url)
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()
    yield url
    admin = await _admin(url)
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await admin.close()


async def _tables(url: str) -> set[str]:
    connection = await asyncpg.connect(url)
    try:
        rows = await connection.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    finally:
        await connection.close()
    return {row["tablename"] for row in rows}


async def test_two_starters_at_once_both_bring_an_empty_database_up(empty_database: str) -> None:
    await asyncio.gather(
        migrate_langgraph_tables(empty_database), migrate_langgraph_tables(empty_database)
    )

    assert await _tables(empty_database) >= LANGGRAPH_TABLES


async def test_a_second_run_on_a_migrated_database_changes_nothing(empty_database: str) -> None:
    await migrate_langgraph_tables(empty_database)
    before = await _tables(empty_database)

    await migrate_langgraph_tables(empty_database)

    assert await _tables(empty_database) == before


async def test_the_checkpoint_tables_keep_no_index_their_primary_key_already_covers(
    empty_database: str,
) -> None:
    await migrate_langgraph_tables(empty_database)

    connection = await asyncpg.connect(empty_database)
    try:
        rows = await connection.fetch(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND indexname LIKE '%thread_id_idx'"
        )
    finally:
        await connection.close()
    assert [row["indexname"] for row in rows] == []
