"""The API booted with MAINTENANCE_MODE on writes nothing to Mongo or Postgres while the cutover copies them."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import os
from pathlib import Path
import socket
import sys
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import httpx
from motor.motor_asyncio import AsyncIOMotorClient
import psycopg
import pytest

pytestmark = [pytest.mark.service, pytest.mark.regression]

API_DIR = Path(__file__).resolve().parents[3]
BOOT_SECONDS = 90
POLL_SECONDS = 0.25
STOP_SECONDS = 15

#: Every object a write could leave in a fresh database: tables, indexes, types, extensions, schemas.
CATALOG_SNAPSHOT = """
    SELECT (SELECT count(*) FROM pg_class), (SELECT count(*) FROM pg_type),
           (SELECT count(*) FROM pg_extension), (SELECT count(*) FROM pg_namespace)
"""


@pytest.fixture
async def fresh_postgres(postgres_url: str) -> AsyncIterator[str]:
    """Create an empty database and yield its URL, as the app reads it."""
    name = f"maintenance_boot_{uuid4().hex[:12]}"
    admin = await psycopg.AsyncConnection.connect(postgres_url, autocommit=True)
    try:
        await admin.execute(f'CREATE DATABASE "{name}"')
        yield urlunsplit(urlsplit(postgres_url)._replace(path=f"/{name}"))
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    finally:
        await admin.close()


async def _catalog(url: str) -> tuple[int, ...]:
    async with await psycopg.AsyncConnection.connect(url) as conn:
        row = await (await conn.execute(CATALOG_SNAPSHOT)).fetchone()
    assert row is not None
    return tuple(row)


async def _serves_health(client: httpx.AsyncClient, api: asyncio.subprocess.Process) -> bool:
    """Poll /health until it answers 200; False when the process exits or the boot times out."""
    try:
        async with asyncio.timeout(BOOT_SECONDS):
            while api.returncode is None:
                try:
                    if (await client.get("/health")).status_code == 200:
                        return True
                except httpx.TransportError:
                    pass
                await asyncio.sleep(POLL_SECONDS)
    except TimeoutError:
        return False
    return False


async def test_a_maintenance_boot_writes_nothing_to_mongo_or_postgres(
    mongodb_url: str, fresh_postgres: str
) -> None:
    """Regression for #2226: startup seeded catalogs, built the checkpointer and indexed Mongo during the copy."""
    mongo_db_name = f"maintenance_boot_{uuid4().hex[:12]}"
    catalog_before = await _catalog(fresh_postgres)
    # Bound here and handed over, so no other process can take the port between pick and bind.
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    env = {
        **os.environ,
        "MAINTENANCE_MODE": "true",
        "MONGO_DB_NAME": mongo_db_name,
        "POSTGRES_URL": fresh_postgres,
        "DATABASE_URL": fresh_postgres,
    }
    api = await asyncio.create_subprocess_exec(
        *(sys.executable, "-m", "uvicorn", "app.main:app", "--fd", str(listener.fileno())),
        pass_fds=(listener.fileno(),),
        cwd=API_DIR,
        env=env,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    mongo: AsyncIOMotorClient = AsyncIOMotorClient(mongodb_url, serverSelectionTimeoutMS=5000)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as client:
            served = await _serves_health(client, api)
            refused = (await client.get("/api/v1/todos")).status_code if served else None
    finally:
        if api.returncode is None:
            api.terminate()
        await asyncio.wait_for(api.wait(), STOP_SECONDS)
        listener.close()
        databases = await mongo.list_database_names()
        await mongo.drop_database(mongo_db_name)
        mongo.close()

    assert mongo_db_name not in databases, "the maintenance boot wrote to Mongo"
    assert await _catalog(fresh_postgres) == catalog_before, (
        "the maintenance boot wrote to Postgres"
    )
    assert served, "the maintenance boot never answered /health"
    assert refused == 503
