"""The timeouts each Postgres role's sessions start with: set by the release step, asserted by schema_db.py check.

Role defaults (ALTER ROLE ... IN DATABASE ... SET), never session SETs: behind PgBouncer's
transaction pooling a SET leaks to whichever client takes the server connection next, while a
role default applies to every connection the role opens. The roles are the users of
POSTGRES_URL (the app) and POSTGRES_MIGRATION_URL (the migrator).
"""

from collections.abc import Mapping
from urllib.parse import unquote, urlsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.constants.db import (
    APP_IDLE_IN_TRANSACTION_SESSION_TIMEOUT,
    APP_LOCK_TIMEOUT,
    APP_STATEMENT_TIMEOUT,
    MIGRATOR_IDLE_IN_TRANSACTION_SESSION_TIMEOUT,
    MIGRATOR_LOCK_TIMEOUT,
    MIGRATOR_STATEMENT_TIMEOUT,
)

#: A role's session defaults: Postgres setting name to value.
RoleSettings = Mapping[str, str]

APP_ROLE_TIMEOUTS: RoleSettings = {
    "statement_timeout": APP_STATEMENT_TIMEOUT,
    "lock_timeout": APP_LOCK_TIMEOUT,
    "idle_in_transaction_session_timeout": APP_IDLE_IN_TRANSACTION_SESSION_TIMEOUT,
}
MIGRATOR_ROLE_TIMEOUTS: RoleSettings = {
    "statement_timeout": MIGRATOR_STATEMENT_TIMEOUT,
    "lock_timeout": MIGRATOR_LOCK_TIMEOUT,
    "idle_in_transaction_session_timeout": MIGRATOR_IDLE_IN_TRANSACTION_SESSION_TIMEOUT,
}


def _role(url: str) -> str:
    user = urlsplit(url).username
    if not user:
        raise ValueError("a Postgres URL without a user names no role to bound")
    return unquote(user)


def role_timeouts(postgres_url: str, migration_url: str | None) -> dict[str, RoleSettings]:
    """Return each role's timeouts, by role name.

    Where one role does both (no migration URL, or the same user), it takes the migrator's,
    so the release step it also runs is not cut off at the app's bounds.
    """
    app_role = _role(postgres_url)
    migrator_role = _role(migration_url) if migration_url else app_role
    if migrator_role == app_role:
        return {app_role: MIGRATOR_ROLE_TIMEOUTS}
    return {app_role: APP_ROLE_TIMEOUTS, migrator_role: MIGRATOR_ROLE_TIMEOUTS}


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def role_timeout_statements(database: str, roles: Mapping[str, RoleSettings]) -> list[str]:
    """Return the ALTER ROLE statements that give each role its timeouts in database."""
    return [
        f"ALTER ROLE {_identifier(role)} IN DATABASE {_identifier(database)} SET {name} = '{value}'"
        for role, settings in roles.items()
        for name, value in settings.items()
    ]


async def apply_role_timeouts(
    connection: AsyncConnection, roles: Mapping[str, RoleSettings]
) -> None:
    """Give each role its timeouts in the database connection is on; a repeat changes nothing."""
    # pragma: no mutate start — SQL keywords and function names are case-insensitive
    database = str(await connection.scalar(text("SELECT current_database()")))
    # pragma: no mutate end
    for statement in role_timeout_statements(database, roles):
        await connection.exec_driver_sql(statement)
