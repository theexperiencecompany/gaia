"""A fake Postgres session seam for unit tests that pin the SQL a store builds."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import ClauseElement


@contextmanager
def patched_session(target: str, session: MagicMock) -> Generator[MagicMock]:
    """Patch the session factory at target so entering its context yields session."""
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=session)
    ctx.__aexit__ = AsyncMock(return_value=None)
    with patch(target, return_value=ctx) as patched:
        yield patched


def new_session(*results: MagicMock) -> MagicMock:
    """Build a session whose execute returns each result in turn and whose commit is awaitable."""
    session = MagicMock()
    session.execute = AsyncMock(side_effect=list(results) if results else None)
    session.commit = AsyncMock()
    return session


def rows(*items: tuple[Any, ...]) -> MagicMock:
    """Build a result whose .all() returns items."""
    result = MagicMock()
    result.all.return_value = list(items)
    return result


def scalar(value: Any) -> MagicMock:
    """Build a result for scalar(), scalar_one() and scalar_one_or_none()."""
    result = MagicMock()
    result.scalar.return_value = value
    result.scalar_one.return_value = value
    result.scalar_one_or_none.return_value = value
    return result


def compiled(statement: ClauseElement) -> tuple[str, dict[str, Any]]:
    """Compile a statement against Postgres: (sql text, bound params)."""
    result = statement.compile(dialect=postgresql.dialect())
    return " ".join(str(result).split()), dict(result.params)


def executed(session: MagicMock) -> list[ClauseElement]:
    """Return the statements passed to session.execute, in call order."""
    return [call.args[0] for call in session.execute.await_args_list]
