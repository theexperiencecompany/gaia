"""The app role the migrator creates: its first session starts bounded, it writes rows, it runs no DDL."""

from collections.abc import AsyncIterator
from urllib.parse import urlencode, urlsplit, urlunsplit

import pytest
from scripts.create_app_role import create_app_role
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool
from tests.helpers import worker_database_url

from app.db.postgresql import create_postgres_engine
from app.db.role_timeouts import APP_ROLE_TIMEOUTS, quoted_identifier

PASSWORD = "it's-the-app"


@pytest.fixture
async def role(pg_engine: AsyncEngine) -> AsyncIterator[str]:
    database = urlsplit(worker_database_url("pgrepo")).path.lstrip("/")
    name = f'gaia-new-app"{database}'
    yield name
    async with pg_engine.begin() as connection:
        if await connection.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :n"), {"n": name}):
            await connection.exec_driver_sql(
                f"ALTER ROLE {quoted_identifier(name)} IN DATABASE {quoted_identifier(database)} RESET ALL"
            )
            await connection.exec_driver_sql(f"DROP OWNED BY {quoted_identifier(name)}")
            await connection.exec_driver_sql(f"DROP ROLE {quoted_identifier(name)}")


def _login_url(role: str) -> str:
    parts = urlsplit(worker_database_url("pgrepo"))
    return urlunsplit(
        parts._replace(
            netloc=f"{parts.hostname}:{parts.port}",
            query=urlencode({"user": role, "password": PASSWORD}),
        )
    )


async def test_the_new_roles_first_session_starts_with_its_timeouts_and_may_write_but_not_alter(
    role: str, pg_engine: AsyncEngine
) -> None:
    async with pg_engine.begin() as connection:
        await create_app_role(connection, role, PASSWORD)

    engine = create_postgres_engine(_login_url(role), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            settings = {
                name: await connection.scalar(text(f"SHOW {name}")) for name in APP_ROLE_TIMEOUTS
            }
            may_write = await connection.scalar(
                text("SELECT has_table_privilege('public.users', 'INSERT')")
            )
            with pytest.raises(ProgrammingError):
                await connection.exec_driver_sql("CREATE TABLE app_role_probe (id int)")
    finally:
        await engine.dispose()

    assert settings == dict(APP_ROLE_TIMEOUTS)
    assert may_write is True


async def test_creating_a_role_that_exists_fails_instead_of_resetting_it(
    role: str, pg_engine: AsyncEngine
) -> None:
    async with pg_engine.begin() as connection:
        await create_app_role(connection, role, PASSWORD)

    with pytest.raises(DBAPIError, match="already exists"):
        async with pg_engine.begin() as connection:
            await create_app_role(connection, role, "another")
