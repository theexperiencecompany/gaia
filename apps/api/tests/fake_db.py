"""A scripted async session for unit tests of a service that talks to Postgres through get_db_session.

It holds the rows a test seeds, hands back the result lists a test queues for each execute, and
records what was added, deleted and executed, so a test asserts on what the service asked for.
"""

from collections.abc import Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from typing import Any
from unittest.mock import patch

from sqlalchemy.dialects import postgresql
from sqlalchemy.sql import ClauseElement


class _Scalars:
    def __init__(self, rows: Sequence[object]) -> None:
        self._rows = list(rows)

    def all(self) -> list[object]:
        return self._rows

    def __iter__(self) -> Iterator[object]:
        return iter(self._rows)


class Result:
    def __init__(self, rows: Sequence[object]) -> None:
        self._rows = list(rows)

    def scalars(self) -> _Scalars:
        return _Scalars(self._rows)

    def first(self) -> object | None:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> object | None:
        return self._rows[0] if self._rows else None


class FakeSession:
    def __init__(
        self,
        objects: Sequence[tuple[type, str, object]] = (),
        results: Sequence[Sequence[object]] = (),
        scalars: Sequence[object] = (),
    ) -> None:
        self.objects: dict[tuple[type, str], object] = {(m, k): o for m, k, o in objects}
        self.results = list(results)
        self.scalar_values = list(scalars)
        self.executed: list[ClauseElement] = []
        self.added: list[object] = []
        self.deleted: list[object] = []
        self.refreshed: list[object] = []
        self.gets: list[tuple[type, str, bool]] = []
        self.commits = 0
        self.commit_error: Exception | None = None

    async def get(self, model: type, key: str, populate_existing: bool = False) -> Any:
        self.gets.append((model, key, populate_existing))
        return self.objects.get((model, key))

    async def execute(self, statement: ClauseElement) -> Result:
        self.executed.append(statement)
        return Result(self.results.pop(0) if self.results else [])

    async def scalar(self, statement: ClauseElement) -> Any:
        self.executed.append(statement)
        return self.scalar_values.pop(0) if self.scalar_values else None

    def add(self, row: object) -> None:
        self.added.append(row)

    async def delete(self, row: object) -> None:
        self.deleted.append(row)

    async def refresh(self, row: object) -> None:
        self.refreshed.append(row)

    async def commit(self) -> None:
        if self.commit_error is not None:
            raise self.commit_error
        self.commits += 1


@contextmanager
def session_in(module: str, *sessions: FakeSession) -> Iterator[None]:
    """Make module's get_db_session hand out these sessions in order, the last one for any more."""
    queue = list(sessions)

    @asynccontextmanager
    async def get_db_session() -> Any:
        yield queue.pop(0) if len(queue) > 1 else queue[0]

    with patch(f"{module}.get_db_session", get_db_session):
        yield


def sql_params(statement: ClauseElement) -> dict[str, object]:
    """Return the bound values of a statement, by the name SQLAlchemy gave them."""
    return dict(statement.compile(dialect=postgresql.dialect()).params)


def sql_text(statement: ClauseElement) -> str:
    """Return the statement's SQL on one line."""
    return " ".join(str(statement.compile(dialect=postgresql.dialect())).split())
