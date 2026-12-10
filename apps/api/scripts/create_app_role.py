"""Create the app's login role as the migrator, with its grants and its session timeouts, in one transaction.

GAIA Cloud runs this once per database, before anything connects as the role. A role the migrator
creates is one it administers, so every release can re-assert the role's timeouts. PlanetScale
refuses ALTER ROLE on a role made in its dashboard. The timeouts are set here, before the first
login, because PgBouncer reuses a server connection with the settings it opened with.

    cd apps/api && GAIA_APP_ROLE_PASSWORD=... uv run python -m scripts.create_app_role <role>
"""

import argparse
import asyncio
import os

from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.pool import NullPool

from app.config.settings import settings
from app.db.postgresql import create_postgres_engine
from app.db.role_timeouts import APP_ROLE_TIMEOUTS, apply_role_timeouts, quoted_identifier

PASSWORD_ENV = "GAIA_APP_ROLE_PASSWORD"
#: Every table's rows, never its shape: the app runs no DDL outside development.
APP_ROLE_GRANTS = ("pg_read_all_data", "pg_write_all_data")


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


async def create_app_role(connection: AsyncConnection, role: str, password: str) -> None:
    """Create role with its grants and timeouts; an existing role fails the transaction."""
    name = quoted_identifier(role)
    await connection.exec_driver_sql(f"CREATE ROLE {name} LOGIN PASSWORD {_literal(password)}")
    await connection.exec_driver_sql(f"GRANT {', '.join(APP_ROLE_GRANTS)} TO {name}")
    await apply_role_timeouts(connection, {role: APP_ROLE_TIMEOUTS})


async def main(role: str) -> None:
    password = os.environ.get(PASSWORD_ENV)
    if not password:
        raise SystemExit(f"Set {PASSWORD_ENV} to the new role's password.")
    if not settings.POSTGRES_MIGRATION_URL:
        raise SystemExit("Set POSTGRES_MIGRATION_URL: only the migrator may create the app role.")
    engine = create_postgres_engine(settings.POSTGRES_MIGRATION_URL, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await create_app_role(connection, role, password)
    finally:
        await engine.dispose()
    print(f"created {role} with {', '.join(APP_ROLE_GRANTS)} and its timeouts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("role", help="the login role to create, without PlanetScale's suffix")
    asyncio.run(main(parser.parse_args().role))
